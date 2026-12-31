from krita import Krita

from .clipboard_guard import ClipboardGuardExtension

Krita.instance().addExtension(ClipboardGuardExtension(Krita.instance()))
