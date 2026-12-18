from copy import deepcopy
from ..native_author.game_export import project_digest
from .context import read_context


def public_value(value):
    """Do not include embedded files when a whole snapshot is inserted or removed."""
    if isinstance(value, dict):
        return {k: public_value(v) for k, v in value.items()
                if k not in ("files", "assetContents")}
    if isinstance(value, list):
        return [public_value(v) for v in value]
    return value


def diff(old, new, path="$"):
    if type(old) is type(new) and old == new:
        return
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            if key in ("files", "assetContents"):
                if old.get(key) != new.get(key):
                    yield dict(path=path+"."+key, old="原文件", new="文件更新")
            elif key not in old or key not in new:
                yield dict(path=path+"."+key, old=old.get(key), new=new.get(key))
            else:
                yield from diff(old[key], new[key], path+"."+key)
    elif isinstance(old, list) and isinstance(new, list):
        for i in range(max(len(old), len(new))):
            yield from diff(old[i] if i < len(old) else None,
                            new[i] if i < len(new) else None, f"{path}[{i}]")
    else:
        yield dict(path=path, old=old, new=new)


class AuthorSession:
    def __init__(self, project, generation):
        read_context(project)
        self.original = deepcopy(project)
        self.candidate = deepcopy(project)
        self.generation = generation
        self.baseline = project_digest(project)
        self.revision = 0
        self.new_document = False
        self.cancelled = False
        self.validation = self.preview = None

    @classmethod
    def blank(cls, package_id, generation, schema_version="0.2.9"):
        from .creation import edit
        return cls(edit({}, "new_project", {"package_id": package_id, "schema_version": schema_version}), generation)

    def cancel(self):
        self.cancelled = True

    def changes(self):
        return [dict(path=item["path"], old=public_value(item["old"]), new=public_value(item["new"]))
                for item in diff(self.original, self.candidate)]

    def replace(self, project):
        if project == self.candidate:
            raise ValueError("候选没有变化，请检查目标值")
        self.candidate = deepcopy(project)
        self.revision += 1
        self.validation = self.preview = None

    def request(self, tool, **args):
        return dict(version="author-tools/1", generation=self.generation,
                    revision=self.revision, tool=tool, args=args)

    def apply(self, current, generation):
        digest = project_digest(self.candidate)
        if (self.cancelled or generation != self.generation
                or project_digest(current) != self.baseline):
            raise ValueError("工程已有改动，请重新预览")
        if self.preview != digest or self.validation != digest or not self.changes():
            raise ValueError("请先预览并验证同一版改动")
        self.cancelled = True
        self.adopted = digest
        return deepcopy(self.candidate)

    def undo(self, current, generation):
        if (generation != self.generation or getattr(self, "adopted", None)
                != project_digest(current)):
            raise ValueError("已有其他修改，不能撤回")
        self.adopted = None
        return deepcopy(self.original)

    def save(self, current, generation, save_project):
        """Only a host callback can choose a destination and write the project."""
        if (generation != self.generation or getattr(self, "adopted", None)
                != project_digest(current)):
            raise ValueError("只能保存刚采用的版本")
        return save_project()

    def run(self, provider, instruction, **options):
        from .provider import drive
        return drive(self, provider, instruction, **options)
