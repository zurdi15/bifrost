from types import ModuleType

from app.notify.messages import en, es

LOCALES: dict[str, ModuleType] = {"es": es, "en": en}


def locale_module(locale: str) -> ModuleType:
    return LOCALES.get((locale or "").lower()[:2], en)
