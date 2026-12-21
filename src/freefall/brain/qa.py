"""Read-only screen Q&A intent classifier (OS-neutral).

Distinguishes pure read-only visual or general questions ("what does this error
mean?", "屏幕上这个报错是什么意思？") from actionable desktop tasks so the
session can execute them safely in Guide (read-only) mode with zero risk of
accidental clicks or typing.

Conservative by design: any hint of an acting, editing, opening, drawing, or
navigation verb returns False so real tasks always run in the user's chosen mode.
"""

from __future__ import annotations

import re

# Any acting, editing, navigation, or screen-markup verb disqualifies read-only routing.
_ZH_ACTION = re.compile(
    r"(?:打开|启动|关闭|关掉|退出|点击|点一下|点开|双击|右键|输入|打字|写入|填写|修改|编辑|改成|改为|"
    r"修复|修一下|修好|处理一下|执行|运行|操作|回复|播放|暂停|清空|重置|重启|关机|锁屏|截图|录屏|"
    r"放大|缩小|刷新|后退|前进|"
    r"删除|删掉|移除|发送|发给|提交|保存|下载|安装|卸载|复制|粘贴|剪切|滚动|翻页|下拉|上拉|"
    r"画一|画个|帮我画|圈一下|圈出|标出|高亮|指向|箭头|拖动|拖拽|切换|按下|按一下|搜索文件|找文件|"
    r"查找文件|买|购买|支付|付款|下单|转账|登录|新建|创建|重命名|移动|调整|设置成|设为|开启)"
)

_EN_ACTION = re.compile(
    r"\b(?:"
    r"click|double[\s-]click|right[\s-]click|tap|open|launch|start|close|quit|exit|"
    r"type|write|enter|fill|edit|change|modify|update|fix|repair|resolve|apply|"
    r"run|execute|reply|play|pause|clear|reset|restart|reboot|shutdown|lock|screenshot|"
    r"delete|remove|send|submit|post|save|download|install|uninstall|copy|paste|cut|"
    r"scroll|page\s+(?:up|down)|draw|circle|highlight|point\s+to|drag|drop|switch|press|"
    r"select|check|uncheck|toggle|turn\s+(?:on|off)|buy|pay|order|checkout|sign\s+in|log\s+in|"
    r"create|rename|move|zoom|reload|refresh|go\s+back|go\s+forward|search\s+for"
    r")\b",
    re.I,
)

# Clear Chinese read-only question patterns.
_ZH_QUESTION = re.compile(
    r"(?:"
    r"这是什么|什么意思|啥意思|报错(?:是什么|原因)|错误(?:是什么|原因)|为什么|"
    r"怎么回事|帮我看看|帮我看一下|帮我看下|看一下|解释一下|解释下|总结一下|总结下|"
    r"概括一下|翻译一下|翻译成|读一下|念一下|告诉我|屏幕上(?:是|显示|有|写着)|"
    r"画面里(?:是|有)|页面上(?:是|有)|当前页面(?:是|有)|有哪些|有多少|是不是|"
    r"能不能解释|怎么解决|如何解决|怎么修|如何修|有什么问题|哪里出错|错在哪"
    r")"
)

# Clear English read-only question patterns.
_EN_QUESTION = re.compile(
    r"^(?:(?:hey\s+freefall|freefall|please|can\s+you|could\s+you|would\s+you)[,\s]+)*"
    r"(?:"
    r"what(?:'s|\s+is|\s+are|\s+does|\s+do|\s+did)?\b|"
    r"why(?:'s|\s+is|\s+are|\s+does|\s+do|\s+did)?\b|"
    r"how\s+(?:do\s+i|to|does|can\s+i|many|much)\b|"
    r"who(?:'s|\s+is|\s+are)?\b|"
    r"where(?:'s|\s+is|\s+are)?\b|"
    r"which\b|"
    r"is\s+(?:this|that|there)\b|"
    r"are\s+(?:these|those|there)\b|"
    r"explain\b|"
    r"summarize\b|"
    r"summarise\b|"
    r"translate\b|"
    r"describe\b|"
    r"tell\s+me\b|"
    r"read\s+(?:this|that|the\s+(?:screen|error|message|text))\b"
    r")",
    re.I,
)


def is_readonly_question(text: str) -> bool:
    """Return True when `text` is clearly a read-only visual or general question."""
    if not isinstance(text, str):
        return False
    s = " ".join(text.strip().split())
    if not s or len(s) < 3 or len(s) > 400:
        return False
    # Never treat quoted commands or action-verb tasks as read-only Q&A.
    if _ZH_ACTION.search(s) or _EN_ACTION.search(s):
        return False
    if _ZH_QUESTION.search(s):
        return True
    if _EN_QUESTION.search(s):
        return True
    # Short Chinese interrogative ending with a question mark (e.g. "这个按钮干嘛的？").
    if s.endswith(("?", "？")) and re.search(r"(?:吗|呢|什么|啥|哪|几|多少|干嘛|咋)", s):
        return True
    return False
