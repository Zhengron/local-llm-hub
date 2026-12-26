"""Read a bounded snapshot of native ComfyUI progress for an existing client ID."""
import asyncio
import json
import sys

import aiohttp


async def main():
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(
            'http://127.0.0.1:8188/ws', params={'clientId': sys.argv[1]}
        ) as socket:
            deadline = asyncio.get_running_loop().time() + 20
            while asyncio.get_running_loop().time() < deadline:
                try:
                    message = await asyncio.wait_for(socket.receive(), timeout=5)
                except asyncio.TimeoutError:
                    continue
                if message.type == aiohttp.WSMsgType.TEXT:
                    value = json.loads(message.data)
                    print(json.dumps(value, ensure_ascii=True)[:3000], flush=True)


asyncio.run(main())
