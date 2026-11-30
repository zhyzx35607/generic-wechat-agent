from G4W.features.native_sop import execute


def run(action: str, arguments: dict | None = None, context_path="G4W-context.json"):
    return execute("supervision", action, arguments, context_path)
