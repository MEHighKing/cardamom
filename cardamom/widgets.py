from gi.repository import Adw, Gtk


def dismantle(widget):
    """Take a widget tree apart so its memory is freed.

    A button whose callback refers to the panel that holds it keeps both alive
    for good: Python can't see that GTK holds the other half of the loop.
    Separating every child from its parent breaks those loops.
    """
    child = widget.get_first_child()
    while child:
        following = child.get_next_sibling()
        dismantle(child)
        child = following
    if hasattr(widget, "let_go"):
        widget.let_go()
    if isinstance(widget, Gtk.MenuButton):
        if popover := widget.get_popover():
            dismantle(popover)
        widget.set_popover(None)
    elif isinstance(widget, Gtk.ListBox):
        widget.set_filter_func(None)
        widget.remove_all()
    elif isinstance(widget, (Gtk.Box, Gtk.Grid, Gtk.Stack)):
        while child := widget.get_first_child():
            if child.get_parent() is not widget:
                break
            widget.remove(child)
    elif isinstance(widget, (Adw.Bin, Gtk.Button, Gtk.CheckButton, Gtk.ScrolledWindow,
                             Gtk.Viewport, Gtk.Popover, Gtk.Expander, Gtk.ListBoxRow)) and (
                                 not isinstance(widget, Adw.PreferencesRow)):
        widget.set_child(None)
        if isinstance(widget, Gtk.Popover) and isinstance(widget.get_parent(), Gtk.TextView):
            widget.unparent()
    elif isinstance(widget, Adw.ToolbarView):
        widget.set_content(None)
