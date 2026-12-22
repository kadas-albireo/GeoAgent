# -*- coding: utf-8 -*-
"""Guards around KADAS C++ calls that crash on arguments Python lets through.

Some KADAS bindings accept arguments the C++ cannot cope with. A Python caller
(a GeoAgent tool, or a PyQGIS script the model writes) gets no exception: KADAS
closes with an access violation instead. The guards here sit in front of those
calls, so every caller is covered whatever version of the ``geoagent`` package
is installed.

* ``KadasViewshedFilter.computeViewshed``: ``progress`` is used unconditionally
  (``kadas/analysis/kadasviewshedfilter.cpp``, ``progress->setLabelText`` after
  the memory check). GeoAgent's ``compute_viewshed`` passes ``None``, which
  closed KADAS 3 on every call (crash in ``Qt6Widgets.dll``). The guard
  supplies a progress dialog built like ``KadasMapToolViewshed`` builds its own.
  ``KadasNineCellFilter.processRaster`` (hillshade, slope) checks ``p`` and
  needs no guard.
* ``KadasGpxRouteAnnotationItem(curve)``: the item keeps and later deletes
  ``curve``, but the binding lacks the ``/Transfer/`` that
  ``QgsAnnotationLineItem( QgsCurve *curve /Transfer/ )`` has. Python therefore
  still owns the curve and frees it when the caller's variable goes away
  (GeoAgent's ``add_gpx_route`` returns right after), and the next map refresh
  reads freed memory (crash in ``kadas_gui.dll``, about a second after the
  route is drawn). The guard hands the curve to the item.
* ``QgsSingleSymbolRenderer.setSymbol``: scripts the model writes often do
  ``sym = renderer.symbol()``, change ``sym``, then ``renderer.setSymbol(sym)``.
  ``setSymbol`` deletes the current symbol, which is ``sym`` itself, and keeps
  the deleted one (crash in ``qgis_core.dll`` or ``ucrtbase.dll`` at the next
  render). The changes already apply in place, so the guard makes that call a
  no-op.
  ``QgsRuleBasedRenderer.Rule.setSymbol`` and
  ``QgsVectorTileBasicRendererStyle.setSymbol`` have the same flaw and the
  same guard.
* ``setRenderer`` on vector tile and raster layers: scripts do
  ``r = layer.renderer()``, change ``r``, then ``layer.setRenderer(r)``. Unlike
  ``QgsVectorLayer``, these layers do not check for their current renderer and
  delete it, which is ``r`` itself (heap corruption in ``ntdll.dll`` at the
  next render, swisstopo vector tile basemap on 27.10). With or without
  data-defined expressions in the style. The changes already apply in place,
  so the guard only repaints and signals the change, and ``r`` stays valid.
  ``QgsVectorTileLayer.setLabeling(layer.labeling())`` is the same case.
* ``QgsRasterBlock.data``: the returned array points into the block's memory.
  ``provider.block(...).data()`` drops the block at once, so the bytes read
  afterwards are freed memory (crash in ``VCRUNTIME140.dll`` on 27.10). The
  guard returns a copy that outlives the block.
* ``QgsGeometry(abstract_geometry)`` takes ownership of its argument. Wrapping
  a geometry that belongs to something else (``feature.geometry().constGet()``,
  ``annotation_item.geometry()``) frees it twice (crash in ``qgis_core.dll``,
  26.10 14:17). The guard wraps a clone instead.

Remove a guard once the KADAS build in use fixes the call itself.
"""

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtWidgets import QProgressDialog

# Position of ``progress`` in KadasViewshedFilter.computeViewshed (KADAS 2.3
# and 3 share the signature): layer, outputFile, outputFormat, observerPos,
# observerPosCrs, observerHeight, targetHeight, observerHeightRelToTerr,
# targetHeightRelToTerr, observerMinVertAngle, observerMaxVertAngle, radius,
# distanceElevUnit, progress, errMsg, ...
_VIEWSHED_PROGRESS_INDEX = 13

_GUARD_MARK = "_kadas_geoagent_guard"


def _make_progress():
    """A progress dialog like the one KADAS' own viewshed tool shows."""
    tr = QCoreApplication.translate
    progress = QProgressDialog(
        tr("KadasMapToolViewshed", "Calculating viewshed..."),
        tr("KadasMapToolViewshed", "Abort"),
        0,
        0,
    )
    progress.setWindowTitle(tr("KadasMapToolViewshed", "Viewshed"))
    progress.setWindowModality(Qt.WindowModality.ApplicationModal)
    return progress


def _guard_viewshed():
    """Wrap ``computeViewshed`` so a missing progress dialog is supplied."""
    try:
        from kadas.kadasanalysis import KadasViewshedFilter
    except ImportError:
        return False

    original = KadasViewshedFilter.computeViewshed
    if getattr(original, _GUARD_MARK, False):
        return True

    def compute_viewshed(*args, **kwargs):
        args = list(args)
        supplied = None
        if len(args) > _VIEWSHED_PROGRESS_INDEX:
            if args[_VIEWSHED_PROGRESS_INDEX] is None:
                supplied = args[_VIEWSHED_PROGRESS_INDEX] = _make_progress()
        elif kwargs.get("progress", ...) is None:
            supplied = kwargs["progress"] = _make_progress()
        try:
            return original(*args, **kwargs)
        finally:
            if supplied is not None:
                supplied.close()
                # deleteLater() on hidden widgets has crashed KADAS later on;
                # delete it now, nothing else holds it.
                sip.delete(supplied)

    compute_viewshed.__doc__ = original.__doc__
    setattr(compute_viewshed, _GUARD_MARK, True)
    KadasViewshedFilter.computeViewshed = staticmethod(compute_viewshed)
    return True


def _guard_gpx_route():
    """Hand the curve given to ``KadasGpxRouteAnnotationItem`` to the item."""
    try:
        from kadas.kadasgui import KadasGpxRouteAnnotationItem
    except ImportError:
        return False

    original = KadasGpxRouteAnnotationItem.__init__
    if getattr(original, _GUARD_MARK, False):
        return True

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        curve = args[0] if args else kwargs.get("curve")
        if curve is not None:
            # The item deletes it in its destructor; Python must not as well.
            sip.transferto(curve, None)

    setattr(__init__, _GUARD_MARK, True)
    KadasGpxRouteAnnotationItem.__init__ = __init__
    return True


def _guard_same_object(cls, setter, getter, on_same=None):
    """Make ``obj.setter(obj.getter())`` skip the setter instead of deleting.

    These setters delete the object they hold before keeping the new one, so
    handing back the held object leaves them with a deleted one. The changes
    made to it already apply in place; ``on_same(obj)`` does whatever else the
    setter would have done (repaint, signals).
    """
    original = getattr(cls, setter)
    if getattr(original, _GUARD_MARK, False):
        return

    def guarded(self, value):
        current = getattr(self, getter)()
        if (
            value is not None
            and current is not None
            and sip.unwrapinstance(value) == sip.unwrapinstance(current)
        ):
            if on_same is not None:
                on_same(self)
            return None
        return original(self, value)

    guarded.__name__ = setter
    guarded.__doc__ = original.__doc__
    setattr(guarded, _GUARD_MARK, True)
    setattr(cls, setter, guarded)


def _repaint_renderer(layer):
    """What ``setRenderer`` does after the swap."""
    layer.rendererChanged.emit()
    layer.emitStyleChanged()
    layer.triggerRepaint()


def _repaint_labeling(layer):
    """What ``setLabeling`` does after the swap."""
    layer.emitStyleChanged()
    layer.triggerRepaint()


def _guard_single_symbol():
    """Make ``x.setSymbol(x.symbol())`` a no-op instead of a deletion."""
    from qgis.core import (
        QgsRuleBasedRenderer,
        QgsSingleSymbolRenderer,
        QgsVectorTileBasicRendererStyle,
    )

    for cls in (
        QgsSingleSymbolRenderer,
        QgsRuleBasedRenderer.Rule,
        QgsVectorTileBasicRendererStyle,
    ):
        _guard_same_object(cls, "setSymbol", "symbol")
    return True


# Layer classes whose setRenderer deletes the current renderer without checking
# that it is not the one passed in. QgsVectorLayer checks and is left alone.
_RENDERER_LAYER_CLASSES = ("QgsVectorTileLayer", "QgsRasterLayer", "QgsPointCloudLayer")


def _guard_set_renderer():
    """Make ``layer.setRenderer(layer.renderer())`` a repaint, not a deletion."""
    import qgis.core

    guarded = False
    for class_name in _RENDERER_LAYER_CLASSES:
        cls = getattr(qgis.core, class_name, None)
        if cls is None:
            continue
        _guard_same_object(cls, "setRenderer", "renderer", _repaint_renderer)
        guarded = True
    # QgsVectorLayer checks for its current labeling; vector tiles do not.
    _guard_same_object(
        qgis.core.QgsVectorTileLayer, "setLabeling", "labeling", _repaint_labeling
    )
    return guarded


def _guard_raster_block_data():
    """Make ``QgsRasterBlock.data()`` return bytes that outlive the block."""
    from qgis.core import QgsRasterBlock
    from qgis.PyQt.QtCore import QByteArray

    original = QgsRasterBlock.data
    if getattr(original, _GUARD_MARK, False):
        return True

    def data(self):
        # QByteArray(bytes) copies; the block is alive for the whole call.
        return QByteArray(original(self).data())

    data.__doc__ = original.__doc__
    setattr(data, _GUARD_MARK, True)
    QgsRasterBlock.data = data
    return True


def _guard_geometry_ownership():
    """Make ``QgsGeometry(abstract_geometry)`` wrap a clone of its argument."""
    from qgis.core import QgsAbstractGeometry, QgsGeometry

    original = QgsGeometry.__init__
    if getattr(original, _GUARD_MARK, False):
        return True

    def __init__(self, *args, **kwargs):
        if len(args) == 1 and isinstance(args[0], QgsAbstractGeometry):
            # The argument may belong to a feature, an item or another
            # geometry; a clone is the geometry's own to delete.
            args = (args[0].clone(),)
        original(self, *args, **kwargs)

    setattr(__init__, _GUARD_MARK, True)
    QgsGeometry.__init__ = __init__
    return True


def install():
    """Install every guard; return the names of those now in place."""
    installed = []
    for name, guard in (
        ("KadasViewshedFilter.computeViewshed", _guard_viewshed),
        ("KadasGpxRouteAnnotationItem", _guard_gpx_route),
        ("setSymbol (single symbol, rule, vector tile style)", _guard_single_symbol),
        ("setRenderer / setLabeling (vector tiles, raster)", _guard_set_renderer),
        ("QgsRasterBlock.data", _guard_raster_block_data),
        ("QgsGeometry(abstract geometry)", _guard_geometry_ownership),
    ):
        try:
            if guard():
                installed.append(name)
        except Exception as exc:
            # A guard that cannot be installed must not stop the plugin.
            print(f"[kadas_geoagent] guard {name} not installed: {exc}")
    return installed
