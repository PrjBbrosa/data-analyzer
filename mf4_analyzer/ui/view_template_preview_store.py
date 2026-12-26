"""Best-effort local preview cache. Its keys are outside the template library."""
import hashlib
import logging

from .view_template_preview import decode, encode


_LOG = logging.getLogger(__name__)
_PREFIX = "view_template/previews/"


def _key(template_id):
    return _PREFIX + hashlib.sha1(template_id.encode()).hexdigest()[:20]


class ViewTemplatePreviewStore:
    def __init__(self, settings):
        self._settings = settings

    def get(self, template_id):
        try:
            return decode(self._settings.value(_key(template_id)))
        except (OSError, RuntimeError, TypeError, ValueError):
            _LOG.warning("Cannot read View template preview", exc_info=True)
            return None

    def put(self, template_id, preview):
        return self._write((_key(template_id),), preview)

    def remove(self, template_id):
        return self._write((_key(template_id),))

    def prune(self, ids):
        keep = {_key(tid) for tid in ids}
        try:
            keys = [k for k in self._settings.allKeys() if k.startswith(_PREFIX) and k not in keep]
        except (OSError, RuntimeError, TypeError, ValueError):
            _LOG.warning("Cannot enumerate View template previews", exc_info=True)
            return False
        return not keys or self._write(keys)

    def _write(self, keys, preview=None):
        settings = self._settings
        previous = {}
        try:
            if not settings.isWritable():
                raise OSError("Settings are read-only")
            payload = encode(preview) if preview is not None else None
            previous = {k: settings.value(k) for k in keys}
            for key in keys:
                if payload is None:
                    settings.remove(key)
                else:
                    settings.setValue(key, payload)
            settings.sync()
            if int(settings.status()):
                raise OSError(f"Settings sync failed ({int(settings.status())})")
        except (OSError, RuntimeError, TypeError, ValueError):
            _LOG.warning("Cannot write View template preview", exc_info=True)
            # A failed sync still leaves the new value in QSettings' memory.
            # Restore it so refresh can retry filling a missing shape later.
            if previous:
                try:
                    for key, value in previous.items():
                        if value is None:
                            settings.remove(key)
                        else:
                            settings.setValue(key, value)
                    settings.sync()
                except (OSError, RuntimeError, TypeError, ValueError):
                    _LOG.warning("Cannot restore View template preview", exc_info=True)
            return False
        return True
