import json
import os
import queue
import random
import socket
import threading

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.screenmanager import ScreenManager, Screen
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.graphics import Color, Rectangle

BASE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(BASE, "cjk.ttf")
if os.path.exists(FONT):
    LabelBase.register(name="Roboto", fn_regular=FONT)

MAX_ROUNDS = 12
MAX_HP = 25
MAX_MP = 12
START_HP = 20
START_MP = 1
START_SKILLS = 4
MAX_SKILLS = 9
DEFAULT_PORT = 5555

SKILLS = {
    "⚡ 闪击": "造成等于当前MP的伤害",
    "💥 重击": "造成MP+3伤害",
    "🌩️ 冲击": "固定5点伤害",
    "⚙️ 战争机器": "MP+3(上限12)",
    "🏰 防御工事": "回复MP/2+2点HP",
    "🎯 伏击": "造成MP/2伤害并回复等量HP",
    "🌀 掠夺": "偷取对手2点MP",
    "💬 无心漫谈": "暗置陷阱：抵挡3伤反弹4伤",
    "📜 计划": "随机获得2个新技能(免费)",
}
SKILL_NAMES = list(SKILLS.keys())
ATTACK_SKILLS = {"⚡ 闪击", "💥 重击", "🌩️ 冲击", "🎯 伏击"}

C1 = (0.3, 0.8, 0.9, 1)
C2 = (1.0, 0.8, 0.3, 1)


def make_state():
    return {"hp": START_HP, "mp": START_MP, "trap": False,
            "skills": random.choices(SKILL_NAMES, k=START_SKILLS)}


def max_actions(r):
    return min(3, (r - 1) // 2 + 1)


def apply_attack(dmg, caster, target):
    if target["trap"]:
        blocked = min(3, dmg)
        final = max(0, dmg - 3)
        target["hp"] -= final
        caster["hp"] -= 4
        target["trap"] = False
        return f"造成{dmg}伤，触发陷阱！抵挡{blocked}(实伤{final})并反弹4伤"
    target["hp"] -= dmg
    return f"造成{dmg}点伤害"


def use_skill(name, caster, target):
    mp = caster["mp"]
    if name == "⚡ 闪击":
        return apply_attack(mp, caster, target)
    if name == "💥 重击":
        return apply_attack(mp + 3, caster, target)
    if name == "🌩️ 冲击":
        return apply_attack(5, caster, target)
    if name == "⚙️ 战争机器":
        g = min(3, MAX_MP - mp)
        caster["mp"] += g
        return f"MP+{g}(当前{caster['mp']})"
    if name == "🏰 防御工事":
        h = min(mp // 2 + 2, MAX_HP - caster["hp"])
        caster["hp"] += h
        return f"回复{h}点HP"
    if name == "🎯 伏击":
        d = max(1, mp // 2)
        h = min(d, MAX_HP - caster["hp"])
        caster["hp"] += h
        return f"回复{h}HP，并{apply_attack(d, caster, target)}"
    if name == "🌀 掠夺":
        s = min(2, target["mp"])
        target["mp"] -= s
        caster["mp"] = min(MAX_MP, caster["mp"] + s)
        return f"偷取{s}点MP"
    if name == "💬 无心漫谈":
        caster["trap"] = True
        return "暗置陷阱！"
    if name == "📜 计划":
        a = 0
        for _ in range(2):
            if len(caster["skills"]) >= MAX_SKILLS:
                break
            caster["skills"].append(random.choice(SKILL_NAMES))
            a += 1
        return f"获得{a}个新技能(免费)"
    return ""


def simulate(sk, ahp, amp, atr, php, pmp, ptr):
    if sk in ATTACK_SKILLS:
        d = amp if sk == "⚡ 闪击" else (amp + 3 if sk == "💥 重击" else (5 if sk == "🌩️ 冲击" else max(1, amp // 2)))
        if sk == "🎯 伏击":
            ahp += min(d, MAX_HP - ahp)
        if ptr:
            php -= max(0, d - 3)
            ahp -= 4
            ptr = False
        else:
            php -= d
    elif sk == "⚙️ 战争机器":
        amp += min(3, MAX_MP - amp)
    elif sk == "🏰 防御工事":
        ahp += min(amp // 2 + 2, MAX_HP - ahp)
    elif sk == "🌀 掠夺":
        s = min(2, pmp)
        pmp -= s
        amp += min(s, MAX_MP - amp)
    elif sk == "💬 无心漫谈":
        atr = True
    return ahp, amp, atr, php, pmp, ptr


def eval_state(ahp, amp, atr, php, pmp, ptr, spent, rnd, mx):
    if php <= 0:
        return 10000 - spent
    if ahp <= 0:
        return -10000
    rl = MAX_ROUNDS - rnd
    hw = 3.2 if ahp <= 9 else (2.3 if ahp <= 15 else 1.6)
    ow = 2.6 if php <= 10 else 2.0
    mw = max(0.2, min(1.8, rl * 0.25))
    cc = 3.8 if mx == 1 else (3.1 if mx == 2 else 2.5)
    if rnd >= MAX_ROUNDS - 1:
        cc = 0.5
    return (ahp * hw - php * ow + (amp - pmp * 0.7) * mw
            + (5.5 if atr else 0) - (4.0 if ptr else 0) - spent * cc)


def ai_choose(ai, player, left, rnd, mx):
    skills = ai["skills"]
    if not skills or left <= 0:
        return None
    if "📜 计划" in skills and len(skills) <= MAX_SKILLS - 1:
        return skills.index("📜 计划")
    best = [eval_state(ai["hp"], ai["mp"], ai["trap"],
                       player["hp"], player["mp"], player["trap"], 0, rnd, mx), None]

    def dfs(rem, ahp, amp, atr, php, pmp, ptr, acts, spent, first):
        if spent > 0:
            s = eval_state(ahp, amp, atr, php, pmp, ptr, spent, rnd, mx)
            if s > best[0]:
                best[0] = s
                best[1] = first
        if acts == 0 or php <= 0 or ahp <= 0:
            return
        seen = set()
        for i in rem:
            sk = skills[i]
            if sk == "📜 计划" or sk in seen:
                continue
            if sk == "💬 无心漫谈" and atr:
                continue
            seen.add(sk)
            n = simulate(sk, ahp, amp, atr, php, pmp, ptr)
            dfs([x for x in rem if x != i], n[0], n[1], n[2], n[3], n[4], n[5],
                acts - 1, spent + 1, i if first is None else first)

    dfs(list(range(len(skills))), ai["hp"], ai["mp"], ai["trap"],
        player["hp"], player["mp"], player["trap"], left, 0, None)
    return best[1]


class HPBar(BoxLayout):
    def __init__(self, name, s, color, **kw):
        super().__init__(orientation="vertical", size_hint_y=None, height=dp(56),
                         padding=dp(4), spacing=dp(2), **kw)
        self.lbl = Label(text="", size_hint_y=None, height=dp(22), color=color, bold=True)
        self.add_widget(self.lbl)
        self.bg = BoxLayout(size_hint_y=None, height=dp(14))
        with self.bg.canvas:
            Color(0.2, 0.2, 0.2)
            self.rect = Rectangle()
        self.bg.bind(pos=lambda i, v: setattr(self.rect, "pos", v),
                     size=lambda i, v: setattr(self.rect, "size", v))
        self.fill = BoxLayout(size_hint_y=None, height=dp(14))
        with self.fill.canvas:
            Color(*color[:3], 1)
            self.rect2 = Rectangle()
        self.fill.bind(pos=lambda i, v: setattr(self.rect2, "pos", v),
                       size=lambda i, v: setattr(self.rect2, "size", v))
        self.add_widget(self.bg)
        self.add_widget(self.fill)
        self.update(name, s, color)

    def update(self, name, s, color):
        trap = "  [陷阱]" if s["trap"] else ""
        self.lbl.text = f"{name}  HP {max(0, s['hp'])}/{MAX_HP}   MP {s['mp']}/{MAX_MP}{trap}"
        ratio = max(0.001, min(1, max(0, s["hp"]) / MAX_HP))
        self.fill.size_hint_x = ratio


class MenuScreen(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        b = BoxLayout(orientation="vertical", padding=dp(20), spacing=dp(12))
        b.add_widget(Label(text="⚔️ 随机技能对决 ⚔️", font_size=dp(26),
                           size_hint_y=None, height=dp(80), color=C1))
        for txt, fn in [
            ("单人 vs AI", lambda *a: App.get_running_app().start_match("ai")),
            ("本地双人", lambda *a: App.get_running_app().start_match("local")),
            ("创建联机房间(房主)", lambda *a: App.get_running_app().start_host_popup()),
            ("加入联机房间(客机)", lambda *a: App.get_running_app().start_join_popup()),
        ]:
            btn = Button(text=txt, size_hint_y=None, height=dp(56), font_size=dp(18))
            btn.bind(on_release=fn)
            b.add_widget(btn)
        b.add_widget(Label(text="联机时底部有聊天框可实时聊天",
                           size_hint_y=None, height=dp(40), color=(0.6, 0.6, 0.6, 1)))
        self.add_widget(b)


class GameScreen(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        root = BoxLayout(orientation="vertical", padding=dp(6), spacing=dp(4))
        self.top = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(112), spacing=dp(2))
        self.p1_box = BoxLayout(size_hint_y=None, height=dp(56))
        self.p2_box = BoxLayout(size_hint_y=None, height=dp(56))
        self.top.add_widget(self.p1_box)
        self.top.add_widget(self.p2_box)
        root.add_widget(self.top)

        self.turn_lbl = Label(text="", size_hint_y=None, height=dp(28), bold=True, color=C1)
        root.add_widget(self.turn_lbl)

        sv = ScrollView(size_hint=(1, 1))
        self.log = Label(text="", size_hint_y=None, halign="left", valign="top",
                         color=(0.9, 0.9, 0.9, 1))
        self.log.bind(width=lambda i, v: setattr(i, "text_size", (v, None)))
        self.log.bind(texture_size=lambda i, v: setattr(i, "height", v[1]))
        sv.add_widget(self.log)
        root.add_widget(sv)

        self.skill_grid = GridLayout(cols=3, size_hint_y=None, height=dp(120), spacing=dp(4))
        root.add_widget(self.skill_grid)

        bar = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(4))
        self.end_btn = Button(text="结束回合")
        self.end_btn.bind(on_release=lambda *a: self.end_turn())
        self.surrender_btn = Button(text="投降", background_color=(0.8, 0.3, 0.3, 1))
        self.surrender_btn.bind(on_release=lambda *a: self.surrender())
        bar.add_widget(self.end_btn)
        bar.add_widget(self.surrender_btn)
        root.add_widget(bar)

        self.chat_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(4))
        self.chat_input = TextInput(hint_text="聊天...", multiline=False)
        self.chat_send = Button(text="发送", size_hint_x=None, width=dp(70))
        self.chat_send.bind(on_release=lambda *a: self.send_chat())
        self.chat_row.add_widget(self.chat_input)
        self.chat_row.add_widget(self.chat_send)
        self.chat_row.opacity = 0
        self.chat_row.disabled = True
        root.add_widget(self.chat_row)
        self.add_widget(root)

        self.mode = "ai"
        self.p1 = None
        self.p2 = None
        self.active = 0
        self.turns = 0
        self.round = 1
        self.actions_left = 1
        self.max_a = 1
        self.log_text = ""
        self.net = None
        self.role = None
        self.waiting_opp = False

    def log_add(self, s):
        self.log_text = s + "\n" + self.log_text
        self.log.text = self.log_text
        self.log.texture_update()

    def start(self, mode, net=None, role=None):
        self.mode = mode
        self.net = net
        self.role = role
        self.p1 = make_state()
        self.p2 = make_state()
        self.active = random.choice([0, 1])
        self.turns = 0
        self.round = 1
        self.log_text = ""
        self.log.text = ""
        self.chat_row.opacity = 1 if net else 0
        self.chat_row.disabled = not bool(net)
        if net:
            net.on_chat = self.on_chat_recv
        first = ""
        if mode == "ai":
            first = "你" if self.active == 0 else "AI"
        elif mode == "local":
            first = "玩家1" if self.active == 0 else "玩家2"
        else:
            first = "玩家1(房主)" if self.active == 0 else "玩家2(客机)"
        self.log_add(f"🎲 {first} 先攻！")
        self.begin_turn()

    def begin_turn(self):
        self.round = (self.turns // 2) + 1
        self.max_a = max_actions(self.round)
        self.actions_left = self.max_a
        cur = self.p1 if self.active == 0 else self.p2
        if len(cur["skills"]) < MAX_SKILLS:
            d = random.choice(SKILL_NAMES)
            cur["skills"].append(d)
            who = "你" if self.active == 0 else "对方"
            self.log_add(f"✨ {who} 抽到: {d}")
        self.refresh()
        if self.mode == "ai" and self.active == 1:
            Clock.schedule_once(lambda dt: self.ai_turn(), 0.6)
        elif self.mode == "online":
            if self.role == "host" and self.active == 1:
                self.waiting_opp = True
                self.net.send_screen(self.snapshot_for_opp(), None)
                self.poll_opp()

    def snapshot_for_opp(self):
        me, opp = (self.p2, self.p1) if self.role == "client" else (self.p1, self.p2)
        return f"对手 HP {max(0, opp['hp'])} MP {opp['mp']} | 你 HP {max(0, me['hp'])} MP {me['mp']}"

    def refresh(self):
        self.p1_box.clear_widgets()
        self.p2_box.clear_widgets()
        self.p1_box.add_widget(HPBar("玩家1", self.p1, C1))
        self.p2_box.add_widget(HPBar("玩家2" if self.mode != "ai" else "AI", self.p2, C2))

        cur = self.p1 if self.active == 0 else self.p2
        if self.mode == "ai":
            who = "玩家1" if self.active == 0 else "AI"
        elif self.mode == "local":
            who = "玩家1" if self.active == 0 else "玩家2"
        else:
            who = "玩家1(房主)" if self.active == 0 else "玩家2(客机)"
        self.turn_lbl.text = f"第 {self.round}/{MAX_ROUNDS} 回合 | {who} 行动 | 剩余 {self.actions_left}/{self.max_a}"

        my_turn = True
        if self.mode == "ai" and self.active == 1:
            my_turn = False
        if self.mode == "online":
            my_turn = (self.role == "host" and self.active == 0) or \
                      (self.role == "client" and self.active == 1)

        self.skill_grid.clear_widgets()
        if my_turn and cur["hp"] > 0:
            for i, sk in enumerate(cur["skills"]):
                b = Button(text=f"[{i+1}] {sk}", font_size=dp(11),
                           size_hint_y=None, height=dp(56))
                b.bind(on_release=lambda btn, idx=i: self.use(idx))
                self.skill_grid.add_widget(b)
        self.end_btn.disabled = not my_turn
        self.surrender_btn.disabled = not (my_turn or self.mode == "ai")

    def use(self, idx):
        cur = self.p1 if self.active == 0 else self.p2
        opp = self.p2 if self.active == 0 else self.p1
        if idx >= len(cur["skills"]):
            return
        if self.mode == "online" and self.role == "client":
            self.net.send_raw({"type": "input", "value": f"act:{idx}"})
            return
        sk = cur["skills"].pop(idx)
        msg = use_skill(sk, cur, opp)
        who = "你" if self.active == 0 else "对方"
        self.log_add(f"▶ {who} 使用 {sk}: {msg}")
        if sk != "📜 计划":
            self.actions_left -= 1
        if self.check_end():
            return
        if self.actions_left <= 0 or not cur["skills"]:
            self.end_turn()
        else:
            self.refresh()

    def end_turn(self):
        if self.mode == "online" and self.role == "client":
            self.net.send_raw({"type": "input", "value": "end"})
            return
        cur = self.p1 if self.active == 0 else self.p2
        cur["mp"] = min(MAX_MP, cur["mp"] + 1)
        self.turns += 1
        if self.check_end():
            return
        if self.turns >= MAX_ROUNDS * 2:
            self.finish()
            return
        self.active = 1 - self.active
        if self.mode == "online" and self.role == "host":
            self.net.send_screen(self.snapshot_for_opp(),
                                 "你的回合" if self.active == 1 else None)
        self.begin_turn()

    def surrender(self):
        if self.mode == "online" and self.role == "client":
            self.net.send_raw({"type": "input", "value": "surrender"})
            return
        self.finish(surrender_by=self.active)

    def check_end(self):
        if self.p1["hp"] <= 0 or self.p2["hp"] <= 0:
            self.finish()
            return True
        return False

    def finish(self, surrender_by=None):
        if surrender_by == 0:
            txt = "玩家1 投降，玩家2 获胜"
        elif surrender_by == 1:
            txt = "玩家2 投降，玩家1 获胜"
        elif self.p1["hp"] == self.p2["hp"]:
            txt = "平局"
        elif self.p1["hp"] > self.p2["hp"]:
            txt = "玩家1 获胜！"
        else:
            txt = "玩家2 获胜！"
        content = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(10))
        content.add_widget(Label(
            text=f"{txt}\n\n最终：P1 HP {max(0, self.p1['hp'])} / P2 HP {max(0, self.p2['hp'])}",
            color=C1))
        btn = Button(text="返回主菜单", size_hint_y=None, height=dp(48))
        popup = Popup(title="对决结束", content=content,
                      size_hint=(0.9, 0.5), auto_dismiss=False)

        def back(*a):
            popup.dismiss()
            App.get_running_app().sm.current = "menu"
            if self.net:
                try:
                    self.net.close()
                except Exception:
                    pass
                self.net = None

        btn.bind(on_release=back)
        content.add_widget(btn)
        popup.open()
        if self.net and self.role == "host":
            self.net.send_screen(f"对局结束：{txt}", None)

    def ai_turn(self):
        if self.active != 1:
            return
        ai, pl = self.p2, self.p1
        while self.actions_left > 0 and ai["skills"] and pl["hp"] > 0 and ai["hp"] > 0:
            idx = ai_choose(ai, pl, self.actions_left, self.round, self.max_a)
            if idx is None:
                break
            sk = ai["skills"].pop(idx)
            msg = use_skill(sk, ai, pl)
            self.log_add(f"🤖 AI 使用 {sk}: {msg}")
            if sk != "📜 计划":
                self.actions_left -= 1
            if pl["hp"] <= 0 or ai["hp"] <= 0:
                break
            self.refresh()
        if self.check_end():
            return
        self.end_turn()

    def send_chat(self):
        if not self.net:
            return
        t = self.chat_input.text.strip()
        if not t:
            return
        self.chat_input.text = ""
        self.net.send_chat(t)
        self.log_add(f"💬 我: {t}")

    def on_chat_recv(self, text):
        self.log_add(f"💬 对手: {text}")

    def poll_opp(self):
        if not self.waiting_opp or not self.net:
            return
        try:
            v = self.net.q.get_nowait()
        except queue.Empty:
            Clock.schedule_once(lambda dt: self.poll_opp(), 0.2)
            return
        if v is None:
            self.log_add("⚠️ 对手断开")
            self.waiting_opp = False
            return
        self.waiting_opp = False
        if v.startswith("act:"):
            idx = int(v.split(":")[1])
            self._apply_opp_action(idx)
        elif v == "end":
            self._after_opp_action()
        elif v == "surrender":
            self.finish(surrender_by=1)

    def _apply_opp_action(self, idx):
        opp = self.p2
        me = self.p1
        if idx >= len(opp["skills"]):
            self._after_opp_action()
            return
        sk = opp["skills"].pop(idx)
        msg = use_skill(sk, opp, me)
        self.log_add(f"▶ 对方 使用 {sk}: {msg}")
        if sk != "📜 计划":
            self.actions_left -= 1
        if self.check_end():
            return
        if self.actions_left <= 0 or not opp["skills"]:
            self._after_opp_action()
            return
        self.refresh()
        self.waiting_opp = True
        self.net.send_screen(self.snapshot_for_opp(), None)
        self.poll_opp()

    def _after_opp_action(self):
        opp = self.p2
        opp["mp"] = min(MAX_MP, opp["mp"] + 1)
        self.turns += 1
        if self.check_end():
            return
        if self.turns >= MAX_ROUNDS * 2:
            self.finish()
            return
        self.active = 0
        self.begin_turn()
        self.net.send_screen(self.snapshot_for_opp(), "你的回合")


class Net:
    def __init__(self, sock):
        self.sock = sock
        self.q = queue.Queue()
        self.on_chat = None
        threading.Thread(target=self.recv_loop, daemon=True).start()

    def recv_loop(self):
        try:
            f = self.sock.makefile("r", encoding="utf-8")
            for line in f:
                try:
                    m = json.loads(line)
                except Exception:
                    continue
                t = m.get("type")
                if t == "chat":
                    if self.on_chat:
                        text = m.get("text", "")
                        Clock.schedule_once(lambda dt, x=text: self.on_chat(x))
                elif t == "input":
                    self.q.put(str(m.get("value", "")))
        except Exception:
            pass
        self.q.put(None)

    def send_raw(self, obj):
        self.sock.sendall((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))

    def send_screen(self, screen, prompt):
        self.send_raw({"type": "screen", "screen": screen, "prompt": prompt})

    def send_chat(self, t):
        self.send_raw({"type": "chat", "text": t})

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class GameApp(App):
    def build(self):
        self.sm = ScreenManager()
        self.menu = MenuScreen(name="menu")
        self.game = GameScreen(name="game")
        self.sm.add_widget(self.menu)
        self.sm.add_widget(self.game)
        return self.sm

    def start_match(self, mode):
        self.sm.current = "game"
        self.game.start(mode)

    def start_host_popup(self):
        c = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        ti = TextInput(hint_text="端口", text=str(DEFAULT_PORT), multiline=False)
        c.add_widget(ti)
        lbl = Label(text="")
        c.add_widget(lbl)
        p = Popup(title="创建联机房间", content=c, size_hint=(0.9, 0.4), auto_dismiss=False)

        def go(*a):
            try:
                port = int(ti.text or DEFAULT_PORT)
            except Exception:
                lbl.text = "端口无效"
                return
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                srv.bind(("0.0.0.0", port))
                srv.listen(1)
            except Exception as e:
                lbl.text = f"失败: {e}"
                return
            lbl.text = "等待玩家加入..."

            def wait():
                try:
                    conn, addr = srv.accept()
                    net = Net(conn)
                    Clock.schedule_once(lambda dt: self._begin_online(net, "host"))
                except Exception as e:
                    Clock.schedule_once(lambda dt: setattr(lbl, "text", f"出错: {e}"))

            threading.Thread(target=wait, daemon=True).start()

        b = Button(text="开始等待", size_hint_y=None, height=dp(48))
        b.bind(on_release=go)
        c.add_widget(b)
        p.open()

    def start_join_popup(self):
        c = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        ip = TextInput(hint_text="房主IP", multiline=False)
        pt = TextInput(hint_text="端口", text=str(DEFAULT_PORT), multiline=False)
        c.add_widget(ip)
        c.add_widget(pt)
        lbl = Label(text="")
        c.add_widget(lbl)
        p = Popup(title="加入联机房间", content=c, size_hint=(0.9, 0.45), auto_dismiss=False)

        def go(*a):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.connect((ip.text.strip(), int(pt.text or DEFAULT_PORT)))
                net = Net(s)
                p.dismiss()
                self._begin_online(net, "client")
            except Exception as e:
                lbl.text = f"连接失败: {e}"

        b = Button(text="连接", size_hint_y=None, height=dp(48))
        b.bind(on_release=go)
        c.add_widget(b)
        p.open()

    def _begin_online(self, net, role):
        self.sm.current = "game"
        self.game.start("online", net=net, role=role)
        net.on_chat = self.game.on_chat_recv


if __name__ == "__main__":
    import traceback
    try:
        GameApp().run()
    except Exception:
        # 捕获错误信息
        err_msg = traceback.format_exc()
        
        # 1. 尝试写入手机公共的 Download 目录（最容易找）
        try:
            with open("/sdcard/Download/skillduel_error.txt", "w", encoding="utf-8") as f:
                f.write(err_msg)
        except:
            pass
            
        # 2. 尝试写入 App 的私有目录（作为备用）
        try:
            from kivy.app import App
            with open(os.path.join(App.get_running_app().user_data_dir, "error.txt"), "w", encoding="utf-8") as f:
                f.write(err_msg)
        except:
            pass
