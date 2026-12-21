"""Exchange Web Services (EWS) 适配器包。"""

from .ews_fetcher import ExchangeEwsFetcher, resolve_ews_url

__all__ = ["ExchangeEwsFetcher", "resolve_ews_url"]
