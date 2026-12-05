"""Select the provider object for the configured provider name.

The module of a provider is imported only when the configuration names that
provider. Tests of the pipeline do not use this module: they pass a fake
provider.
"""
from __future__ import annotations

import importlib
from typing import Any

from dream.config import PROVIDERS, Config
from dream.errors import UsageError

# The class of each provider in its module `dream.providers.<name>`.
PROVIDER_CLASSES = {"openai": "OpenAIProvider", "anthropic": "AnthropicProvider"}


def get_provider(config: Config) -> Any:
    """Return the provider object for `config.models.provider`.

    Raise `UsageError` when the name is not set, when it is not a known
    provider, or when the module of the provider does not exist.
    """
    name = config.models.provider
    if not name:
        raise UsageError(
            "The configuration names no provider. Set 'models.provider' to one of: " + ", ".join(PROVIDERS) + "."
        )
    if name not in PROVIDERS or name not in PROVIDER_CLASSES:
        raise UsageError(f"'{name}' is not a known provider. The providers are: " + ", ".join(PROVIDERS) + ".")
    module_name = f"dream.providers.{name}"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name != module_name:
            raise
        raise UsageError(f"The provider '{name}' is not available in this version of the tool.") from exc
    provider_class = getattr(module, PROVIDER_CLASSES[name], None)
    if provider_class is None:
        raise UsageError(f"The provider '{name}' is not available in this version of the tool.")
    from dream.providers.http import HttpTransport

    return provider_class(HttpTransport())
