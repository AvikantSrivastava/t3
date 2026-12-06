"""Run the agent: python -m t3.agent (or the `t3-agent` script)."""

import logging
import os

import uvicorn


class ComponentFilter(logging.Filter):
    """Label each line with a short component: t3.gossip.x -> gossip, uvicorn.y -> uvicorn."""

    def filter(self, record):

        parts = record.name.split(".")
        record.component = parts[1] if parts[0] == "t3" and len(parts) > 1 else parts[0]
        return True


def main():

    handler = logging.StreamHandler()
    handler.addFilter(ComponentFilter())
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(component)-8s %(message)s")
    )

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(), handlers=[handler]
    )

    uvicorn.run(
        "t3.agent.app:create_app",
        factory=True,
        host=os.getenv("AGENT_HOST", "0.0.0.0"),
        port=int(os.getenv("AGENT_PORT", "9000")),
        log_config=None,
        # One line per gossip ping is noise; set ACCESS_LOG=true to see them
        access_log=os.getenv("ACCESS_LOG", "false").lower() == "true",
    )


if __name__ == "__main__":
    main()
