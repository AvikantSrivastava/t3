import argparse
import logging
import os

import uvicorn


class ComponentFilter(logging.Filter):
    def filter(self, record):

        parts = record.name.split(".")
        record.component = parts[1] if parts[0] == "t3" and len(parts) > 1 else parts[0]
        return True


def configure_logging():

    handler = logging.StreamHandler()
    handler.addFilter(ComponentFilter())
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(component)-8s %(message)s")
    )

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(), handlers=[handler]
    )


def serve(app, host_env, port_env, default_port, factory=False):

    configure_logging()

    uvicorn.run(
        app,
        factory=factory,
        host=os.getenv(host_env, "0.0.0.0"),
        port=int(os.getenv(port_env, str(default_port))),
        log_config=None,
        access_log=os.getenv("ACCESS_LOG", "false").lower() == "true",
    )


def agent():

    serve("t3.agent.app:create_app", "AGENT_HOST", "AGENT_PORT", 9000, factory=True)


def gossip():

    os.environ.setdefault("ROUTING_ENABLED", "false")
    os.environ.setdefault("CHECKPOINTING_ENABLED", "false")

    agent()


def gateway():

    serve("t3.gateway.main:app", "GATEWAY_HOST", "GATEWAY_PORT", 7000)


def fake_engine():

    from t3.devtools.fake_engine import serve as serve_engine

    parser = argparse.ArgumentParser(description="Stand-in llama.cpp server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument(
        "--port", type=int, default=int(os.getenv("ENGINE_PORT", "8000"))
    )
    parser.add_argument(
        "--slot-save-path",
        default=os.getenv("SLOT_SAVE_PATH", "/var/lib/t3/slots"),
        help="Directory for slot save files, like llama-server's",
    )
    parser.add_argument("--parallel", type=int, default=4, help="Number of slots")
    parser.add_argument(
        "--name", help="shown in every answer (default: $NODE_ID $MODEL_TYPE)"
    )
    args = parser.parse_args()

    serve_engine(args.host, args.port, args.name, args.slot_save_path, args.parallel)


def chatter():

    from t3.devtools.chatter import main

    main()


def kvbench():

    from t3.devtools.kvbench import main

    main()


def local_cluster():

    from t3.devtools.local_cluster import main

    main()
