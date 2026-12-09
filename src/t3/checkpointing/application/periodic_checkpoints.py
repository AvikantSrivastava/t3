import logging

from t3.checkpointing.domain.checkpoint import CheckpointError

logger = logging.getLogger(__name__)


def run_periodic_checkpoints(service, slot_id, interval, stop):

    while not stop.wait(interval):
        try:
            result = service.checkpoint_if_changed(slot_id)
        except CheckpointError as exc:
            logger.warning(f"Periodic checkpoint of slot {slot_id} failed: {exc}")
            continue

        if result is None:
            logger.debug(f"Slot {slot_id} empty or unchanged; no upload")
        else:
            logger.info(
                f"Checkpointed slot {slot_id} as {result['name']}:"
                f" {result['n_tokens']} tokens, {result['n_bytes'] / 1e6:.0f} MB"
            )
