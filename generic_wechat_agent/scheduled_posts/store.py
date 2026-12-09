from __future__ import annotations

from generic_wechat_agent.broadcast_scheduler import BroadcastScheduler


class ScheduledPosts(BroadcastScheduler):
    """面向定时消息功能的调度器入口，复用既有广播存储和投递流程。

    与 BroadcastScheduler 使用相同的 state 文件和方法合同，便于后台切换
    到清晰的功能命名，同时保留已创建预约的状态和发送结果。
    """
