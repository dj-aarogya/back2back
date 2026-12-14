"""Labels auf Papier über einen normalen Drucker (GTK-Druckdialog, unter Windows der des Systems).

Jedes Label wird so groß wie auf dem 12-mm-Band gedruckt (je Zeile 6 mm hoch) (wahlweise vergrößert oder
verkleinert) und bekommt einen dünnen grauen Rahmen als Schnittlinie. Die Labels liegen ohne
Abstand nebeneinander und untereinander, damit ein Schnitt zwei Labels trennt. Ein Label,
das breiter als die Seite ist, wird mit allen anderen zusammen auf Seitenbreite verkleinert.
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

import labelrender as lr
import ptouch

TAPE_MM = 12.0                  # Höhe eines Labels = Bandbreite
FRAME_MM = 0.2                  # Strichstärke der Schnittlinie
FRAME_GRAY = 0.6

_print_settings = None          # Auswahl im Druckdialog (Drucker, Papier …) für die Sitzung


def frame_height_mm(renderer):
    """Höhe eines Labels bei 100 %: 12 mm (Bandbreite) für zwei Zeilen, je Zeile 6 mm."""
    return TAPE_MM / lr.ROWS * renderer.rows


def label_size_mm(renderer, widths, scale=1.0):
    """(Breite, Höhe) eines Labels auf Papier in mm."""
    return ptouch.dots_to_mm(renderer.label_width(widths)) * scale, frame_height_mm(renderer) * scale


def fit_scale(sizes_at_1, scale, page_width):
    """Gewünschter Maßstab, höchstens so groß, dass das breiteste Label auf die Seite passt."""
    widest = max((w for w, _h in sizes_at_1), default=0)
    return min(scale, page_width / widest) if widest else scale


def arrange(sizes, page_width, page_height):
    """Verteilt Labels (Größen in mm) zeilenweise auf Seiten: links nach rechts, dann die
    nächste Zeile. Ergebnis: [[(Index, x, y), …] je Seite]."""
    pages, page = [], []
    x = y = row_height = 0.0
    eps = 1e-6
    for index, (width, height) in enumerate(sizes):
        if x > 0 and x + width > page_width + eps:            # neue Zeile
            x, y, row_height = 0.0, y + row_height, 0.0
        if y > 0 and y + height > page_height + eps:          # neue Seite
            pages.append(page)
            page, x, y, row_height = [], 0.0, 0.0, 0.0
        page.append((index, x, y))
        x += width
        row_height = max(row_height, height)
    if page:
        pages.append(page)
    return pages


def draw_label(cr, renderer, tracks, widths, x, y, scale, color):
    """Ein Label samt Schnittrahmen an (x, y) in mm."""
    width, height = label_size_mm(renderer, widths, scale)
    cr.save()
    cr.translate(x, y)
    cr.set_source_rgb(FRAME_GRAY, FRAME_GRAY, FRAME_GRAY)
    cr.set_line_width(FRAME_MM)
    cr.rectangle(0, 0, width, height)
    cr.stroke()
    cr.rectangle(0, 0, width, height)
    cr.clip()
    cr.scale(scale, scale)
    cr.translate(0, (frame_height_mm(renderer) - ptouch.dots_to_mm(renderer.height)) / 2)
    dot = 25.4 / ptouch.DPI
    cr.scale(dot, dot)
    renderer.draw(cr, tracks, widths, color)
    cr.restore()


def page_count(renderer, labels, scale, page_width, page_height):
    """(Seitenzahl, tatsächlicher Maßstab) für die angegebene Seitengröße."""
    sizes = [label_size_mm(renderer, widths) for _tracks, widths in labels]
    scale = fit_scale(sizes, scale, page_width)
    return len(arrange([(w * scale, h * scale) for w, h in sizes], page_width, page_height)), scale


def default_page_size():
    """Bedruckbare Fläche (Breite, Höhe) in mm des zuletzt gewählten Papiers, sonst der
    Voreinstellung (z. B. A4)."""
    setup = Gtk.PageSetup()
    paper = _print_settings.get_paper_size() if _print_settings is not None else None
    if paper is not None:
        setup.set_paper_size_and_default_margins(paper)
    if _print_settings is not None and \
            _print_settings.get_orientation() == Gtk.PageOrientation.LANDSCAPE:
        setup.set_orientation(Gtk.PageOrientation.LANDSCAPE)
    return setup.get_page_width(Gtk.Unit.MM), setup.get_page_height(Gtk.Unit.MM)


def print_labels(parent, renderer, labels, scale=1.0, color=True, export_pdf=None):
    """Öffnet den Druckdialog und druckt labels = [(Tracks, Spaltenbreiten)].
    export_pdf: Pfad -> ohne Dialog als PDF schreiben (für Tests).
    Rückgabe: (Seitenzahl oder None bei Abbruch, Fehlertext oder None)."""
    global _print_settings
    op = Gtk.PrintOperation(job_name="Back2Back Labels", embed_page_setup=True)
    op.set_unit(Gtk.Unit.MM)
    if _print_settings is not None:
        op.set_print_settings(_print_settings)
    state = {"pages": []}

    def begin(operation, context):
        width, height = context.get_width(), context.get_height()
        sizes = [label_size_mm(renderer, widths) for _tracks, widths in labels]
        state["scale"] = fit_scale(sizes, scale, width)
        state["pages"] = arrange([(w * state["scale"], h * state["scale"]) for w, h in sizes],
                                 width, height)
        operation.set_n_pages(max(len(state["pages"]), 1))

    def draw(_operation, context, number):
        cr = context.get_cairo_context()
        for index, x, y in state["pages"][number] if state["pages"] else []:
            tracks, widths = labels[index]
            draw_label(cr, renderer, tracks, widths, x, y, state["scale"], color)

    op.connect("begin-print", begin)
    op.connect("draw-page", draw)
    try:
        if export_pdf:
            op.set_export_filename(export_pdf)
            result = op.run(Gtk.PrintOperationAction.EXPORT, parent)
        else:
            result = op.run(Gtk.PrintOperationAction.PRINT_DIALOG, parent)
    except GLib.Error as err:
        return None, f"Drucken fehlgeschlagen: {err.message}"
    if result == Gtk.PrintOperationResult.ERROR:
        return None, "Drucken fehlgeschlagen."
    if result != Gtk.PrintOperationResult.APPLY:
        return None, None
    if not export_pdf:
        _print_settings = op.get_print_settings()
    return len(state["pages"]), None
