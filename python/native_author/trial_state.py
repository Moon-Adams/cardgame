"""Ephemeral author trials. All state changes go through existing runtime operations."""
from dataclasses import replace

from rules_v1.domain import match
from rules_v1.domain.region import adjust_quantity
from rules_v1.model.instance import MatchState
from rules_v1.runtime.facilities import FACILITY_PREFIX, facility_level, recycle_facility, upgrade_facility
from rules_v1.runtime.marks import Marks


class TrialState:
    def __init__(self):
        self.state = MatchState(match_id="author-trial", package_ref="draft", semantic_version="1.0.0")
        self.marks = Marks()
        self.uses = {}
        self.serial = 0

    def mark(self, target, name, action, uses=None):
        key = (target, name)
        active = self.marks.has(target, name)
        if action == "授予":
            if active:
                raise ValueError("这个对象已有此标记。")
            if uses is not None and (type(uses) is not int or uses <= 0):
                raise ValueError("请将使用次数设为正整数，或留空手动移除。")
            self.marks = self.marks.grant(target, name)
            self.uses[key] = uses
        elif not active:
            raise ValueError("请先授予标记。")
        elif action == "使用一次":
            if self.uses[key] is None:
                raise ValueError("请先设置使用次数，或直接移除标记。")
            if self.uses[key] > 1:
                self.uses[key] -= 1
            else:
                self.marks = self.marks.revoke(target, name)
                del self.uses[key]
        elif action == "移除":
            self.marks = self.marks.revoke(target, name)
            del self.uses[key]
        else:
            raise ValueError("请选择标记操作。")

    def _with_region(self, region):
        if region in self.state.regions:
            return self.state
        return match.create_region(self.state, region, "region")

    def site(self, target, name, purpose, action, level=None):
        state = self._with_region(target)
        if purpose == "facility":
            current = facility_level(state.regions[target], name)
            if action == "回收":
                if not current:
                    raise ValueError("这里还没有设施。")
                state = recycle_facility(state, target, name)
            elif action == "升级":
                if not current:
                    raise ValueError("请先建造设施。")
                state = upgrade_facility(state, target, name, max_level=current + 1)
            elif action == "建造":
                if current:
                    raise ValueError("这里已有这座设施，可以升级。")
                if level is None:
                    level = 1
                if type(level) is not int or level < 1:
                    raise ValueError("建造时默认等级须大于零。")
                # One installation even for a high default level.
                region = adjust_quantity(state.regions[target], "stock", FACILITY_PREFIX + name, level)
                state = replace(state, regions={**state.regions, target: region})
            else:
                raise ValueError("请选择设施操作。")
        else:
            # Each flag or disease cube placed in the trial is a distinct instance.
            if action == "放置":
                state = match.insert_unplaced(state, self._new_id(name), target)
                self.serial += 1
            elif action == "收回":
                members = self._members(target, name)
                if not members:
                    raise ValueError("这里还没有放置这件物料。")
                state = self._with_region("reserve")
                state = match.transfer_members(state, target, "reserve", [members[-1]])
            else:
                raise ValueError("请选择摆放操作。")
        self.state = state

    def _new_id(self, name):
        return f"{len(name)}:{name}:{self.serial}"

    def _members(self, target, name):
        region = self.state.regions.get(target)
        prefix = f"{len(name)}:{name}:"
        return [item for item in region.members if item.startswith(prefix)] if region else []

    def count(self, target, name, mode):
        region = self.state.regions.get(target)
        if not region:
            return 0
        if mode == "facility":
            return facility_level(region, name)
        if mode == "balance":
            return region.balances.get(name, 0)
        if mode == "inventory":
            return region.stocks.get(name, 0)
        return len(self._members(target, name))

    def quantity(self, target, name, mode, delta):
        if type(delta) is not int or not delta:
            raise ValueError("请输入数量。")
        if self.count(target, name, mode) + delta < 0:
            raise ValueError("数量不足，不能扣除。")
        state = self._with_region(target)
        if mode == "token":
            if delta > 0:
                if delta > 100:
                    raise ValueError("独立筹码每次最多试放 100 枚。")
                for i in range(delta):
                    state = match.insert_unplaced(state, f"{len(name)}:{name}:{self.serial+i}", target)
                self.serial += delta
            else:
                state = self._with_region("reserve")
                state = match.transfer_members(state, target, "reserve", self._members(target, name)[:-delta])
        elif mode in ("inventory", "balance"):
            kind = "stock" if mode == "inventory" else "balance"
            region = adjust_quantity(state.regions[target], kind, name, delta)
            state = replace(state, regions={**state.regions, target: region})
        else:
            raise ValueError("请先选择资源的表示方式。")
        self.state = state
