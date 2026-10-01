import importlib

def load_adapter(module_name, class_name, **kwargs):
    module = importlib.import_module(module_name)
    return getattr(module, class_name)(**kwargs)
