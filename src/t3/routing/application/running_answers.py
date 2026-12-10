import logging
import time
from contextlib import closing
from threading import Condition, Lock, Thread

from t3.routing.infrastructure.engine_client import EngineUnavailable, RequestRejected

logger = logging.getLogger(__name__)

# How long an answer nobody reads keeps the engine busy. A gateway finds another
# proxy well within this.
ABANDONED_AFTER_SECONDS = 30
KEEP_FINISHED_SECONDS = 60


class RunningAnswer:
    def __init__(self, tokens, text):

        self.chunks = [{"tokens": tokens, "text": text}] if tokens else []
        self.finished = False
        self.readers = 0
        self.unread_since = time.monotonic()
        self.changed = Condition()

    def add(self, chunk):

        with self.changed:
            self.chunks.append(chunk)
            self.changed.notify_all()

    def finish(self):

        with self.changed:
            self.finished = True
            self.changed.notify_all()

    def read(self, position):

        with self.changed:
            self.readers += 1

        try:
            while True:
                with self.changed:
                    self.changed.wait_for(
                        lambda: self.finished or len(self.chunks) > position
                    )
                    new_chunks = self.chunks[position:]
                    finished = self.finished

                position += len(new_chunks)
                yield from new_chunks

                if finished:
                    return

        finally:
            with self.changed:
                self.readers -= 1
                self.unread_since = time.monotonic()

    def unread_for(self, seconds):

        with self.changed:
            return not self.readers and time.monotonic() - self.unread_since > seconds

    def lost(self):

        with self.changed:
            return self.finished and not (
                self.chunks and {"done", "error"} & self.chunks[-1].keys()
            )

    def token_count(self):

        with self.changed:
            return sum(len(chunk.get("tokens", ())) for chunk in self.chunks)


class RunningAnswers:
    """Answers this node is generating, by request id. Each runs in its own
    thread, so it outlives the proxy that asked for it."""

    def __init__(self, generate):

        self.generate = generate
        self.answers = {}
        self.lock = Lock()

    def stream(self, request_id, query, tokens, text):

        with self.lock:
            self._forget_finished()
            answer = self.answers.get(request_id)

            # With tokens, the proxy is moving an answer here from a lost worker
            if not tokens and answer is not None and not answer.lost():
                return answer.read(0)

            answer = self.answers[request_id] = RunningAnswer(tokens, text)

        # The proxy already has what it sent; only a later one needs it
        reader = answer.read(len(answer.chunks))
        Thread(target=self._run, args=(answer, query, tokens), daemon=True).start()
        return reader

    def token_count(self, request_id):

        with self.lock:
            answer = self.answers.get(request_id)

        return None if answer is None or answer.lost() else answer.token_count()

    def _run(self, answer, query, tokens):

        try:
            with closing(self.generate(query, tokens)) as chunks:
                for chunk in chunks:
                    answer.add(chunk)

                    if answer.unread_for(ABANDONED_AFTER_SECONDS):
                        logger.warning("Dropped an answer that no proxy is reading")
                        break

        except RequestRejected as exc:
            answer.add({"error": str(exc)})

        except EngineUnavailable as exc:
            logger.warning(str(exc))

        except Exception:
            logger.exception("Generating an answer failed")

        finally:
            answer.finish()

    def _forget_finished(self):

        self.answers = {
            request_id: answer
            for request_id, answer in self.answers.items()
            if not (answer.finished and answer.unread_for(KEEP_FINISHED_SECONDS))
        }
