from __future__ import annotations

import subprocess

from control.firewall import CHAIN_FWD, CHAIN_IN, session_firewall_installed, session_firewall_rules
from control.settings import Settings
from control.tests.conftest import BIND, _settings


def test_session_firewall_rules_split_chains() -> None:
    rules = session_firewall_rules("172.30.0.0/24", "goblin-sess0", BIND, turn_enabled=False)
    assert rules[0][1] == CHAIN_FWD
    assert rules[-1][1] == CHAIN_IN
    # W3-R2 F-018/F-046: the FWD chain ends in DROP (no direct internet, no session-to-session);
    # the pre-fix terminal RETURN must not come back.
    fwd_drop = [
        "-A",
        CHAIN_FWD,
        "-i",
        "goblin-sess0",
        "-s",
        "172.30.0.0/24",
        "-j",
        "DROP",
    ]
    fwd_rules = [r for r in rules if r[1] == CHAIN_FWD]
    assert fwd_rules[-1] == fwd_drop
    assert ["-A", CHAIN_FWD, "-i", "goblin-sess0", "-s", "172.30.0.0/24", "-j", "RETURN"] not in rules
    assert rules[-1] == ["-A", CHAIN_IN, "-i", "goblin-sess0", "-s", "172.30.0.0/24", "-j", "DROP"]


def test_session_firewall_rules_allow_proxy_to_neko() -> None:
    rules = session_firewall_rules(
        "172.30.0.0/24",
        "goblin-sess0",
        BIND,
        turn_enabled=False,
        proxy_ip="172.30.0.2",
    )
    proxy_rule = [
        "-A",
        CHAIN_FWD,
        "-i",
        "goblin-sess0",
        "-s",
        "172.30.0.2",
        "-d",
        "172.30.0.0/24",
        "-p",
        "tcp",
        "--dport",
        "8080",
        "-j",
        "ACCEPT",
    ]
    assert proxy_rule in rules


def test_session_firewall_rules_turn_accepts_coturn() -> None:
    rules = session_firewall_rules("172.30.0.0/24", "goblin-sess0", BIND, turn_enabled=True)
    turn_tcp = [
        "-A",
        CHAIN_FWD,
        "-i",
        "goblin-sess0",
        "-s",
        "172.30.0.0/24",
        "-m",
        "conntrack",
        "--ctorigdst",
        BIND,
        "-p",
        "tcp",
        "--dport",
        "3478",
        "-j",
        "ACCEPT",
    ]
    assert turn_tcp in rules


def _completed(code: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=code, stdout=stdout, stderr=stderr)


def _reformat_iptables_s(chain: str, rule_args: list[str]) -> str:
    """Approximate real `iptables -S` normalization (not equal to generator text)."""
    parts = list(rule_args)
    out: list[str] = [f"-A {chain}"]
    i = 0
    # move -s before -i when both appear (kernel often prints -s first)
    if "-s" in parts and "-i" in parts:
        si = parts.index("-s")
        ii = parts.index("-i")
        if si > ii:
            s = parts[si : si + 2]
            del parts[si : si + 2]
            ii = parts.index("-i")
            parts[ii + 2 : ii + 2] = s
    while i < len(parts):
        tok = parts[i]
        if tok == "--ctstate" and i + 1 < len(parts) and parts[i + 1] == "ESTABLISHED,RELATED":
            out.extend(["-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED"])
            i += 2
            continue
        if tok == "-p" and i + 1 < len(parts):
            proto = parts[i + 1]
            out.extend(["-p", proto, "-m", proto])
            i += 2
            rest_i = i
            while rest_i < len(parts) and parts[rest_i] not in {"-j"}:
                if parts[rest_i] == "-m" and parts[rest_i + 1] == "conntrack":
                    out.extend(parts[rest_i : rest_i + 2])
                    rest_i += 2
                    if rest_i < len(parts) and parts[rest_i] == "--ctorigdst":
                        out.extend(parts[rest_i : rest_i + 2])
                        rest_i += 2
                    continue
                out.append(parts[rest_i])
                rest_i += 1
            out.extend(parts[rest_i:])
            break
        out.append(tok)
        i += 1
    return " ".join(out)


class FakeIptables:
    """Answers -C by exact rule args; -S returns reformatted lines so string-compare regressions fail."""

    def __init__(self, rules: list[list[str]]) -> None:
        self.rules = rules
        self.check_fail: set[tuple[str, tuple[str, ...]]] = set()
        self.extra_append: dict[str, int] = {}
        self.jumps = True
        self.deny_all = False

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        if self.deny_all:
            return _completed(1)
        if len(args) < 4 or args[0] != "sudo" or args[2] != "iptables":
            return _completed(1)
        verb = args[3]
        if verb == "-C":
            chain = args[4]
            body = tuple(args[5:])
            if (chain, body) in self.check_fail:
                return _completed(1)
            if chain in {CHAIN_FWD, CHAIN_IN}:
                for rule in self.rules:
                    if rule[1] == chain and tuple(rule[2:]) == body:
                        return _completed(0)
                return _completed(1)
            if chain == "DOCKER-USER" and body == ("-i", "goblin-sess0", "-j", CHAIN_FWD):
                return _completed(0 if self.jumps else 1)
            if chain == "INPUT" and body == ("-i", "goblin-sess0", "-j", CHAIN_IN):
                return _completed(0 if self.jumps else 1)
            return _completed(1)
        if verb == "-S":
            chain = args[4]
            append = [_reformat_iptables_s(r[1], r[2:]) for r in self.rules if r[1] == chain]
            extra = self.extra_append.get(chain, 0)
            for _ in range(extra):
                append.append(f"-A {chain} -s 172.30.0.0/24 -j DROP")
            body = f"-N {chain}\n" + "\n".join(append) + ("\n" if append else "")
            return _completed(0, body)
        return _completed(1)


def _settings_firewall(tmp_path) -> Settings:
    return _settings(tmp_path, goblin_session_subnet="172.30.0.0/24", goblin_session_bridge="goblin-sess0")


def _lab_rules(settings: Settings) -> list[list[str]]:
    return session_firewall_rules(
        settings.goblin_session_subnet,
        settings.goblin_session_bridge,
        settings.goblin_bind_ip,
        turn_enabled=False,
    )


def test_session_firewall_installed_all_present_true(tmp_path) -> None:
    settings = _settings_firewall(tmp_path)
    fake = FakeIptables(_lab_rules(settings))
    assert session_firewall_installed(settings, iptables_runner=fake) is True


def test_session_firewall_installed_one_check_fails_false(tmp_path) -> None:
    settings = _settings_firewall(tmp_path)
    rules = _lab_rules(settings)
    fake = FakeIptables(rules)
    missing = [r for r in rules if r[1] == CHAIN_FWD][-1]
    fake.check_fail.add((missing[1], tuple(missing[2:])))
    assert session_firewall_installed(settings, iptables_runner=fake) is False


def test_session_firewall_installed_extra_rule_count_false(tmp_path) -> None:
    settings = _settings_firewall(tmp_path)
    fake = FakeIptables(_lab_rules(settings))
    fake.extra_append[CHAIN_FWD] = 1
    assert session_firewall_installed(settings, iptables_runner=fake) is False


def test_session_firewall_installed_missing_jump_false(tmp_path) -> None:
    settings = _settings_firewall(tmp_path)
    fake = FakeIptables(_lab_rules(settings))
    fake.jumps = False
    assert session_firewall_installed(settings, iptables_runner=fake) is False


def test_session_firewall_installed_sudo_denied_false(tmp_path) -> None:
    settings = _settings_firewall(tmp_path)
    fake = FakeIptables(_lab_rules(settings))
    fake.deny_all = True
    assert session_firewall_installed(settings, iptables_runner=fake) is False


def test_session_firewall_installed_not_string_compare_on_s_output(tmp_path) -> None:
    """-S lines are reformatted; presence must come from -C, not text equality."""
    settings = _settings_firewall(tmp_path)
    rules = _lab_rules(settings)
    fake = FakeIptables(rules)
    s = fake(["sudo", "-n", "iptables", "-S", CHAIN_FWD]).stdout or ""
    generator = " ".join(rules[0])
    assert generator not in s
    assert "RELATED,ESTABLISHED" in s
    assert session_firewall_installed(settings, iptables_runner=fake) is True