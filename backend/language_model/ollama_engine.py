"""Automatic local engine selection: Ollama on desktop, llama-server on Android."""
from ollama_engine_ollama import OllamaEngine as DesktopEngine, DEFAULT_MODEL
from llama_server_engine import LlamaServerEngine


class OllamaEngine:
    def __init__(self, model=DEFAULT_MODEL, timeout=240):
        self.model = model
        self.timeout = timeout
        self.history = []
        self.backend = None

    def _select(self):
        if self.backend is not None:
            return self.backend
        desktop = DesktopEngine(self.model, self.timeout)
        try:
            models = desktop.list_models()
            if any(name.split(":", 1)[0] == self.model for name in models):
                self.backend = desktop
                return self.backend
        except RuntimeError:
            pass
        mobile = LlamaServerEngine(self.model, max(self.timeout, 300))
        mobile.list_models()
        self.backend = mobile
        return self.backend

    def list_models(self):
        try:
            return self._select().list_models()
        except RuntimeError:
            self.backend = None
            raise

    def set_model(self, model):
        backend = self._select()
        backend.set_model(model)
        self.model = model
        self.history = []

    def reset_history(self):
        if self.backend is not None:
            self.backend.reset_history()
        self.history = []

    def respond(self, message, knowledge_context="", on_token=None):
        backend = self._select()
        backend.history = list(self.history)
        answer = backend.respond(message, knowledge_context, on_token)
        self.history = list(backend.history)
        self.model = backend.model
        return answer
