"""
gdpm models.version 测试.

覆盖 Version 的属性/比较/哈希/类型回退与 VersionConstraint.matches.
"""

from __future__ import annotations

import operator

import pytest

from gdpm.models.version import Version, VersionConstraint


def test_version_properties() -> None:
    """属性读取: 主次修订号与原始串回显."""
    v = Version("1.2.3")

    assert (v.major, v.minor, v.patch) == (1, 2, 3)
    assert str(v) == "1.2.3"


def test_version_accepts_v_prefix_and_normalizes() -> None:
    """构造时接受 v 前缀与通道后缀并保持可比较."""
    assert Version("v1.2.3").major == 1
    assert Version("1.2.3") == Version("1.2.3")
    assert Version("v1.2.3") == Version("1.2.3")


def test_version_ordering() -> None:
    """大小比较按数值序而非字符串序."""
    assert Version("4.10.0") > Version("4.7.0")
    assert Version("4.7.0") < Version("4.10.0")
    assert Version("1.0.0") <= Version("1.0.0")
    assert Version("1.0.0") >= Version("1.0.0")
    assert Version("1.0.0") == Version("1.0.0")
    assert Version("1.0.0") != Version("1.0.1")


def test_version_hash_in_set() -> None:
    """等值版本哈希一致, 可用于集合去重."""
    assert {Version("1.0.0"), Version("v1.0.0"), Version("1.0.1")} == {
        Version("1.0.0"),
        Version("1.0.1"),
    }


def test_version_comparison_with_other_type_raises() -> None:
    """与非 Version 类型比较: 顺序比较抛 TypeError, 相等回退为 False."""
    import operator

    with pytest.raises(TypeError):
        operator.lt(Version("1.0.0"), "1.0.0")
    assert (Version("1.0.0") == "1.0.0") is False


def test_version_is_prerelease() -> None:
    """预发布标记识别."""
    assert Version("1.0.0").is_prerelease is False
    assert Version("2.0.0-rc1").is_prerelease is True


def test_constraint_matches() -> None:
    """约束匹配与字符串回显."""
    caret = VersionConstraint("^1.0.0")

    assert caret.matches(Version("1.5.0")) is True
    assert caret.matches(Version("2.0.0")) is False
    assert str(caret) == "^1.0.0"

    exact = VersionConstraint("==1.2.3")
    assert exact.matches(Version("1.2.3")) is True
    assert exact.matches(Version("1.2.4")) is False


@pytest.mark.parametrize("op", [operator.le, operator.gt, operator.ge])
def test_ordering_dunder_with_other_type_raises(op) -> None:
    """<=/>/>= 与非 Version 比较: dunder 回 NotImplemented → TypeError."""
    with pytest.raises(TypeError):
        op(Version("1.0.0"), "1.0.0")
