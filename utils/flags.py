class StopFlag:
    """Mutable stop flag for print control threads."""

    def __init__(self):
        self.stop = False


class Outputting:
    """Mutable output status flag for voltage control threads."""

    def __init__(self):
        self.outputting = False
