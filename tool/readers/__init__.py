"""One module per forum software. Adding a module with a Platform subclass is all a new one needs."""
import importlib, os, pkgutil

from readers.base import Platform


def platforms():
    """{key: class} of every platform module in this folder."""
    for m in pkgutil.iter_modules([os.path.dirname(__file__)]):
        if m.name != 'base':
            importlib.import_module(f'readers.{m.name}')
    found, todo = {}, list(Platform.__subclasses__())
    while todo:
        c = todo.pop()
        todo += c.__subclasses__()
        if c.key:
            found[c.key] = c
    return dict(sorted(found.items()))
