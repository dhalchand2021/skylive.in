"""wmic verbs that stop services, kill processes or uninstall software."""

from freefall.safety.gate import windows_deny


def test_wmic_destructive_call_is_denied():
    for text in (
        'wmic service where name="spooler" call stopservice',
        "wmic service where name='spooler' call StopService",
        "wmic process where \"name='x.exe'\" call terminate",
        "wmic process call terminate",
        'wmic product where "name like \'x\'" call uninstall',
        "wmic.exe service call stopservice",
        'cmd /c wmic service where name="spooler" call stopservice',
        "powershell -c \"wmic process call terminate\"",
    ):
        assert windows_deny(text), text


def test_wmic_queries_are_allowed():
    for text in (
        "wmic logicaldisk get name",
        'wmic service where name="spooler" get state',
        "wmic process list brief",
        "wmic os get caption",
        "echo wmic service call stopservice",
    ):
        assert not windows_deny(text), text
