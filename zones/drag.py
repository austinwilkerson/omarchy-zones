"""Drag vs resize tracking: latch target and resize cancellation for one pointer gesture."""


class PointerGesture:
    """Latch a target and resize cancellation for one real pointer gesture."""
    def __init__(self):
        self.held = False
        self.address = None
        self.last_at = None
        self.last_size = None
        self.moving = False
        self.resized = False
        self.cancelled = False

    def update(self, pointer, client):
        held = bool(pointer and (pointer['left'] or pointer['right']))
        released = self.held and pointer is not None and not held
        address = client.get('address') if client else None
        at = tuple(client.get('at', [])) if client else ()
        size = tuple(client.get('size', [])) if client else ()
        if held and not self.held:
            self.address = address
            self.last_at, self.last_size = at, size
            self.moving = False
            self.resized = bool(pointer['right'])
            self.cancelled = not bool(address)
        if (held or released) and self.held:
            if address != self.address:
                self.cancelled = True
            if size != self.last_size:
                self.resized = True
            elif at != self.last_at:
                self.moving = True
            if pointer and pointer['right']:
                self.resized = True
            self.last_at, self.last_size = at, size
        if pointer is None:
            self.cancelled = True
        result = dict(held=held, released=released, moving=self.moving,
                      resized=self.resized, cancelled=self.cancelled, address=self.address,
                      snap=released and self.moving and not self.resized and not self.cancelled)
        self.held = held
        if not held:
            self.moving = False
        return result
