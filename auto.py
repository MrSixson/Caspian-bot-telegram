"""One-shot entry point for GitHub Actions."""
import asyncio
import logging

from publisher import run


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(run())
