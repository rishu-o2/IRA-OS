from __future__ import annotations

import asyncio
from .runtime import create_assistant


async def _repl() -> None:
    assistant = create_assistant()
    print("IRA-OS CLI. Type /quit to exit.")
    try:
        while True:
            try:
                text = input("You: ")
            except EOFError:
                break
            if text.strip().lower() in {"/quit", "/exit"}:
                break
            reply = await assistant.handle(text, "owner", "pc", [])
            print(f"IRA: {reply.reply}")
    finally:
        store = getattr(assistant.memory, "_store", None)
        if store:
            store.close()


def main() -> None:
    asyncio.run(_repl())


if __name__ == "__main__":
    main()
