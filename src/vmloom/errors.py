from __future__ import annotations
from .i18n import t


class VmloomError(Exception):
    """Error carrying a message key and parameters (localized for human-facing output)."""

    def __init__(self, key: str, **params):
        self.key, self.params = key, params
        super().__init__(t(key, "en", **params))  # MCP/LLM output is always stable English.

    def localized(self, lang: str) -> str:
        """Return a human-facing CLI message, using the '<key>_cli' variant when available."""
        from .i18n import MESSAGES
        key = self.key + "_cli"
        if key not in MESSAGES["en"]:
            key = self.key
        from .humanize import humanize
        return humanize(t(key, lang, **self.params), lang, self.params.get("vm"))


class PolicyError(VmloomError): ...
class NotFoundError(VmloomError): ...
class StateError(VmloomError): ...
class NotSupportedError(VmloomError): ...
class ExecError(VmloomError): ...
class AmbiguousError(VmloomError): ...
class ConfigError(VmloomError): ...


class HintedExecError(ExecError):
    """Command failure recognized by the catalog (diagnostics.py): message, code, and guidance."""

    def __init__(self, base: ExecError, issues):
        self.base, self.issues = base, issues
        from .diagnostics import hint_line
        self.key, self.params = base.key, base.params
        Exception.__init__(self, f"{base} || {hint_line(issues, 'en')}")

    def localized(self, lang: str) -> str:
        from .diagnostics import hint_line
        from .humanize import humanize
        return f"{self.base.localized(lang)}\n  -> {humanize(hint_line(self.issues, lang), lang)}"
