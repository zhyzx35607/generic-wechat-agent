from G4W.features.native_sop import execute


def run(action: str, arguments: dict | None = None):
    return execute("dida", action, arguments)
