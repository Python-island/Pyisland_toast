"""整个应用共用一个 WebEngine profile，并提供显式销毁入口。

Qt WebEngine 在 profile 被销毁、而 ``QWebEnginePage`` 还活着时会打印
``Release of profile requested but WebEnginePage still not deleted``。
以前每个通知窗口各建一个 profile，窗口销毁时 profile 先于 page 被删，
所以每关一个窗口就打一条警告。现在改成应用级单例：窗口只创建 page，
退出时先销毁窗口（连带 page），再调用 :func:`release_profile`。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

#: 共享的 off-the-record profile；用模块级引用持有，避免被 Python 回收。
_profile = None


def shared_profile():
    """返回应用级共享 profile，第一次调用时创建。"""
    global _profile
    if _profile is None:
        from PySide6.QtWebEngineCore import QWebEngineProfile

        profile = QWebEngineProfile()
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
        )
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        _profile = profile
    return _profile


def destroy_object(obj: object | None) -> None:
    """立即销毁一个 Qt 对象。

    ``deleteLater()`` 在事件循环已经退出时不会被处理，退出阶段必须立即销毁，
    否则窗口和 page 会活到解释器收尾，profile 释放时又会出现顺序问题。
    """
    if obj is None:
        return
    try:
        import shiboken6

        shiboken6.delete(obj)
    except Exception:  # noqa: BLE001 - 退回延迟销毁
        logger.debug("立即销毁失败，改用 deleteLater", exc_info=True)
        delete_later = getattr(obj, "deleteLater", None)
        if callable(delete_later):
            try:
                delete_later()
            except Exception:  # noqa: BLE001 - 退出阶段不再抛错
                logger.debug("deleteLater 也失败", exc_info=True)


def release_profile() -> None:
    """释放共享 profile；必须在所有窗口（连带 page）销毁之后调用。"""
    global _profile
    profile = _profile
    _profile = None
    if profile is not None:
        destroy_object(profile)


__all__ = ["destroy_object", "release_profile", "shared_profile"]
