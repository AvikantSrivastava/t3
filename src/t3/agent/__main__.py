"""Run the agent: python -m t3.agent (or the `t3-agent` script)."""

import logging
import os

import uvicorn


def main():

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    uvicorn.run(
        "t3.agent.app:create_app",
        factory=True,
        host=os.getenv("AGENT_HOST", "0.0.0.0"),
        port=int(os.getenv("AGENT_PORT", "9000")),
        log_config=None,
    )


if __name__ == "__main__":
    main()
