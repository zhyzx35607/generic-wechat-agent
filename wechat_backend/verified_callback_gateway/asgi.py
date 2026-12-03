"""Deployment factory: ``uvicorn wechat_backend.verified_callback_gateway.asgi:create_app --factory``."""

from .application import GatewayConfig, create_app as _create_app


def create_app():
    """Create an app from WECHAT_* environment settings."""
    return _create_app(GatewayConfig.from_env())
