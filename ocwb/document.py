"""The config being edited: path based access with undo/redo."""
import copy

from . import plistio


class Document:
    LIMIT = 200

    def __init__(self, root):
        self.root = root
        self._undo, self._redo = [], []
        self._saved = plistio.dumps(root)

    # ---- state ----
    @property
    def dirty(self):
        return plistio.dumps(self.root) != self._saved

    def mark_saved(self):
        self._saved = plistio.dumps(self.root)

    def get(self, path):
        node = self.root
        for part in path:
            node = node[part]
        return node

    def exists(self, path):
        try:
            self.get(path)
            return True
        except (KeyError, IndexError, TypeError):
            return False

    def checkpoint(self):
        self._undo.append(copy.deepcopy(self.root))
        del self._undo[:-self.LIMIT]
        self._redo.clear()

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(self.root)
        self.root = self._undo.pop()
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(self.root)
        self.root = self._redo.pop()
        return True

    # ---- edits ----
    def set(self, path, value):
        if not path:
            raise ValueError("Cannot replace the whole document.")
        parent = self.get(path[:-1])
        old = parent[path[-1]] if (isinstance(parent, list) or path[-1] in parent) else None
        if type(old) is type(value) and old == value:
            return
        self.checkpoint()
        self.get(path[:-1])[path[-1]] = value

    def add(self, path, key, value):
        """Add a child to the dict or array at path; returns the new child's path."""
        node = self.get(path)
        if isinstance(node, dict):
            if not key:
                raise ValueError("A key name is required.")
            if key in node:
                raise ValueError(f"“{key}” already exists here.")
            plistio.check_text(key)
            self.checkpoint()
            self.get(path)[key] = value
            return path + (key,)
        if isinstance(node, list):
            self.checkpoint()
            node = self.get(path)
            index = len(node) if key is None else key
            node.insert(index, value)
            return path + (index,)
        raise ValueError("Only dictionaries and arrays can have children.")

    def delete(self, path):
        self.checkpoint()
        del self.get(path[:-1])[path[-1]]

    def rename(self, path, new_key):
        parent = self.get(path[:-1])
        if not isinstance(parent, dict):
            raise ValueError("Array items have no name.")
        if new_key == path[-1]:
            return path
        if not new_key or new_key in parent:
            raise ValueError("That name is empty or already used.")
        plistio.check_text(new_key)
        self.checkpoint()
        parent = self.get(path[:-1])
        items = [(new_key if k == path[-1] else k, v) for k, v in parent.items()]
        parent.clear()
        parent.update(items)
        return path[:-1] + (new_key,)

    def duplicate(self, path):
        parent = self.get(path[:-1])
        value = copy.deepcopy(parent[path[-1]])
        if isinstance(parent, list):
            return self.add(path[:-1], path[-1] + 1, value)
        name, n = f"{path[-1]} copy", 2
        while name in parent:
            name, n = f"{path[-1]} copy {n}", n + 1
        return self.add(path[:-1], name, value)

    def move(self, path, step):
        parent = self.get(path[:-1])
        keys = list(range(len(parent))) if isinstance(parent, list) else list(parent)
        old = keys.index(path[-1])
        new = old + step
        if not 0 <= new < len(keys):
            return path
        self.checkpoint()
        parent = self.get(path[:-1])
        if isinstance(parent, list):
            parent[old], parent[new] = parent[new], parent[old]
            return path[:-1] + (new,)
        items = list(parent.items())
        items[old], items[new] = items[new], items[old]
        parent.clear()
        parent.update(items)
        return path
