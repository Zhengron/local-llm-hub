"""H3 task contracts; mocks never load weights or stop real services."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from http.server import ThreadingHTTPServer

from services import model_manager_server as m


class H3Tasks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=m.ROOT / 'temp')
        self.root = Path(self.temp.name)
        (self.root / 'outputs').mkdir()
        self.root_patch = patch.object(m, 'ROOT', self.root)
        self.root_patch.start()
        self.tasks_patch = patch.dict(m._tasks, {}, clear=True)
        self.tasks_patch.start()
        self.audit_patch = patch.object(m, 'audit')
        self.audit_patch.start()

    def tearDown(self):
        self.audit_patch.stop()
        self.tasks_patch.stop()
        self.root_patch.stop()
        self.temp.cleanup()

    def task(self, running=True, service='minimax-h3'):
        process = Mock(pid=98765, returncode=None if running else 0)
        process.poll.return_value = None if running else 0
        return dict(id='test', service=service, status='running', process=process,
                    started_at='2026-09-08', log_path=self.root / 'test.log',
                    output='outputs/test.webm')

    def test_defaults_and_parameter_boundaries(self):
        command, _ = m.build_task_command('minimax-h3', {'prompt': 'test'}, 'new')
        for flag, value in [('-Width', '640'), ('-Height', '384'), ('-VideoFrames', '124'), ('-Steps', '8')]:
            self.assertEqual(command[command.index(flag)+1], value)
        for params in [{'width': 641}, {'height': 385}, {'video_frames': 25}, {'steps': 31},
                       {'video_frames': 363}, {'width': True}, {'width': 320.5}, {'prompt': ''},
                       {'prompt': 'x'*4001}, {'output': 'test.webm'}, {'output': '../escape.webm'}]:
            with self.subTest(params=str(params)[:80]), self.assertRaises(ValueError):
                m.build_task_command('minimax-h3', {'prompt': 'test', **params}, 'new')
        (self.root/'outputs/test.webm').write_bytes(b'existing')
        with self.assertRaises(ValueError):
            m.build_task_command('minimax-h3', {'prompt':'test','output':'outputs/test.webm'}, 'new')
        m.build_task_command('minimax-h3', {'prompt':'test','video_frames':362,'steps':30}, 'new')

    def test_first_and_last_frame_paths(self):
        (self.root/'frame.png').write_bytes(b'image fixture')
        params = {'prompt':'test', 'first_frame':'frame.png', 'last_frame':'frame.png'}
        command, _ = m.build_task_command('minimax-h3', params, 'new')
        self.assertIn('-FirstFrame', command)
        self.assertIn('-LastFrame', command)
        for service, frame in [('minimax-h3-aftermidnight','frame.png'), ('minimax-h3','outputs'),
                               ('minimax-h3','absent.png')]:
            with self.assertRaises(ValueError):
                m.build_task_command(service, {'prompt':'test','first_frame':frame}, 'new')
        (self.root/'not-image.txt').write_text('fixture')
        with self.assertRaises(ValueError):
            m.build_task_command('minimax-h3', {'prompt':'test','first_frame':'not-image.txt'}, 'new')

    def test_finished_task_stays_visible_without_running_flag(self):
        task = self.task(False)
        m._tasks['test'] = task
        state = m.service_state(m.services_by_id()['minimax-h3'])
        self.assertFalse(state['running'])
        self.assertEqual(state['task']['status'], 'succeeded')
        self.assertEqual(state['state'], 'cli')

    def test_serial_gpu_tasks_and_relaunch_after_finish(self):
        task = self.task()
        m._tasks['test'] = task
        with self.assertRaisesRegex(RuntimeError, 'already running'):
            m.launch_task('minimax-h3-aftermidnight', {'prompt':'test'})
        task['process'].poll.return_value = 0
        task['process'].returncode = 0
        with patch.object(m, 'service_state', return_value={'running':False}), patch.object(m.subprocess, 'Popen', return_value=self.task()['process']), patch.object(m, 'WindowsTaskJob'):
            result = m.launch_task('minimax-h3', {'prompt':'test'}, False)
        self.assertEqual(result['task']['status'], 'running')

    def test_owned_job_cleanup_and_launch_failures(self):
        task = self.task()
        task['job'] = Mock()
        job = task['job']
        m._tasks['test'] = task
        m.cancel_task('test')
        job.terminate.assert_called_once()
        job.close.assert_called_once()
        self.assertEqual(task['status'], 'cancelled')
        task = self.task(False)
        task['job'] = Mock()
        job = task['job']
        m.task_summary(task)
        job.close.assert_called_once()
        for fail_spawn in [True, False]:
            process = self.task()['process']
            with patch.object(m, 'service_state', return_value={'running':False}), patch.object(m, 'WindowsTaskJob') as job_type, patch.object(m.subprocess, 'Popen', return_value=process, side_effect=OSError('spawn') if fail_spawn else None):
                job_type.return_value.attach_and_resume.side_effect = OSError('assign')
                with self.assertRaises(OSError):
                    m.launch_task('minimax-h3', {'prompt':'test'})
                job_type.return_value.close.assert_called_once()
                if not fail_spawn:
                    process.kill.assert_called_once()

    def test_windows_job_handles_resume_termination_and_failures(self):
        import sys
        from services.windows_task_job import WindowsTaskJob
        api = Mock(JobObjectExtendedLimitInformation=9, JobObjectBasicAccountingInformation=1,
                   JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE=8192)
        api.QueryInformationJobObject.return_value = {'BasicLimitInformation':{'LimitFlags':0}}
        with patch.dict(sys.modules, {'win32job':api}):
            job = WindowsTaskJob()
        process = Mock(_handle=123)
        with patch('services.windows_task_job.ctypes.WinDLL') as dll:
            dll.return_value.NtResumeProcess.return_value = 0
            job.attach_and_resume(process)
            dll.return_value.NtResumeProcess.return_value = -1
            with self.assertRaises(OSError):
                job.attach_and_resume(process)
        api.QueryInformationJobObject.side_effect = [{'ActiveProcesses':1},{'ActiveProcesses':0}]
        with patch('services.windows_task_job.time.sleep'):
            job.terminate()
        api.QueryInformationJobObject.side_effect = None
        api.QueryInformationJobObject.return_value = {'ActiveProcesses':1}
        with patch('services.windows_task_job.time.monotonic', side_effect=[0,6]):
            with self.assertRaises(RuntimeError):
                job.terminate()
        job.close()
        api.QueryInformationJobObject.side_effect = OSError('query failed')
        with patch.dict(sys.modules, {'win32job':api}), self.assertRaises(OSError):
            WindowsTaskJob()

    def test_no_switch_refuses_conflict(self):
        with patch.object(m, 'service_state', return_value={'running':True}):
            with self.assertRaisesRegex(RuntimeError, 'Stop conflicting'):
                m.launch_task('minimax-h3', {'prompt':'test'}, False)

    def test_http_start_and_switch_refuse_active_cli(self):
        with patch.object(m, 'service_state', side_effect=lambda s: {'running':s['id']=='minimax-h3'}), patch.object(m, 'run_manager') as run:
            for action in ['start','switch']:
                with self.assertRaises(RuntimeError):
                    m.perform_action(action, 'qwen-text')
            run.assert_not_called()

    def test_stop_all_cancels_cli_and_reports_failures(self):
        for error in [None, RuntimeError('cannot cancel')]:
            m._tasks['test'] = self.task()
            with patch.object(m, 'service_state', return_value={'running':False}), patch.object(m, 'cancel_task', side_effect=error) as cancel:
                result = m.perform_action('stop-all')
                cancel.assert_called_once_with('test')
                self.assertEqual(bool(result['failures']), bool(error))
                self.assertEqual(result['stopped'], [] if error else ['minimax-h3'])

    def test_output_download_is_task_scoped(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), m.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def get():
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            try:
                conn.request('GET', '/api/tasks/test/output')
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()
        try:
            self.assertEqual(get()[0], 404)
            task = self.task()
            m._tasks['test'] = task
            self.assertEqual(get()[0], 404)
            task['status'] = 'succeeded'
            self.assertEqual(get()[0], 404)
            (self.root/'outputs/test.webm').write_bytes(b'video fixture')
            self.assertEqual(get(), (200, b'video fixture'))
            task['output'] = 'frame.png'
            self.assertEqual(get()[0], 404)
            task['output'] = None
            self.assertEqual(get()[0], 404)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == '__main__':
    unittest.main()
