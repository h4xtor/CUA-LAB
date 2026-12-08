"""Provider selection. Neither model backend owns the choice."""
import os
from .local_provider import LocalVisionProvider
from .provider import OpenRouterProvider


def create_provider(root):
    """Choose the provider from environment configuration.

    ``auto`` prefers an explicitly configured local endpoint, then OpenRouter
    when a key is present, and otherwise a local server on the default port so
    the first health check tells the user what to start.
    """
    choice = (os.getenv('CUA_LAB_PROVIDER', 'auto') or 'auto').strip().lower()
    if choice in ('local', 'ollama', 'lmstudio', 'lm-studio', 'llama.cpp', 'llamacpp', 'vllm', 'localai'):
        return LocalVisionProvider(root)
    if choice == 'openrouter':
        return OpenRouterProvider(root)
    if choice != 'auto':
        raise ValueError('CUA_LAB_PROVIDER must be auto, local or openrouter')
    if os.getenv('CUA_LAB_BASE_URL', '').strip():
        return LocalVisionProvider(root)
    if os.getenv('OPENROUTER_API_KEY', '').strip():
        return OpenRouterProvider(root)
    return LocalVisionProvider(root)
