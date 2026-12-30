# SPDX-License-Identifier: GPL-3.0-or-later

from krita import Krita

from .shortcuts import ShortcutsExtension

Krita.instance().addExtension(ShortcutsExtension(Krita.instance()))
