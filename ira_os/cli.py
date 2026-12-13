from __future__ import annotations

import asyncio
from .runtime import create_runtime


async def _repl() -> None:
    runtime = create_runtime()
    assistant = runtime.assistant
    print("IRA-OS CLI. Type /quit to exit.")
    try:
        while True:
            try:
                text = input("You: ")
            except EOFError:
                break
            if text.strip().lower() in {"/quit", "/exit"}:
                break
            reply = await assistant.handle(text, "owner", "cli", [])
            print(f"IRA: {reply.reply}")
    finally:
        for close in runtime.closers:
            close()


def main() -> None:
    asyncio.run(_repl())


if __name__ == "__main__":
    main()
