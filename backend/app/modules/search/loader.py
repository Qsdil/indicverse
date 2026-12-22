"""Load the embedding model in the background, so that the api does not wait for it (m140)."""

import logging
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)

RETRY_SECONDS = 15
MAX_RETRY_SECONDS = 600


class ModelLoader:
    """A thread that loads the model at the start, and again after each call of request.

    Ollama stops a load when the client goes away. Each public request goes away after some
    seconds, so a public request alone cannot load the model.
    """

    def __init__(self, load: Callable[[], None]) -> None:
        self._load = load
        self._wanted = threading.Event()
        self._stopped = threading.Event()

    def start(self) -> None:
        self._wanted.set()
        threading.Thread(target=self._run, name="model-loader", daemon=True).start()

    def request(self) -> None:
        """Ask for a load, and do not wait for it."""
        self._wanted.set()

    def stop(self) -> None:
        """Tell the thread to stop. Do not wait for a load that is not complete."""
        self._stopped.set()
        self._wanted.set()

    def _run(self) -> None:
        wait = RETRY_SECONDS
        while True:
            self._wanted.wait()
            self._wanted.clear()
            if self._stopped.is_set():
                return
            try:
                self._load()
                wait = RETRY_SECONDS
            except Exception as error:
                if self._stopped.is_set():
                    return
                log.warning("The embedding model is not loaded. Next attempt later: %s", error)
                self._stopped.wait(wait)
                wait = min(wait * 2, MAX_RETRY_SECONDS)
                self._wanted.set()
