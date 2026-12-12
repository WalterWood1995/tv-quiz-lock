"""电视答题屏保的测试：不连路由器、不碰电视。运行：.venv\\Scripts\\python -m unittest discover tests"""
import http.client
import configparser
import json
import random
import re
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from homecontrol import daemon, quiz
from homecontrol.quizserver import QuizHandler, start_quiz_server


class MathGeneratorTest(unittest.TestCase):
    def test_every_question_has_four_distinct_options(self):
        gen = quiz.MathGenerator(random.Random(1))
        for difficulty in quiz.DIFFICULTIES:
            for grade in (7, 8, 9):
                for _ in range(400):
                    q = gen.generate(difficulty, grade)
                    self.assertEqual(len(set(q.options)), 4, q.stem)
                    self.assertIn(q.answer, range(4))
                    self.assertEqual(q.difficulty, difficulty)

    def test_marked_answers_are_mathematically_right(self):
        gen = quiz.MathGenerator(random.Random(2))
        sup = {"²": "**2", "³": "**3", "⁴": "**4"}
        checked = 0
        for _ in range(2000):
            q = gen.generate(random.Random(checked).choice(list(quiz.DIFFICULTIES)), 9)
            right = q.options[q.answer]
            if m := re.fullmatch(r"计算：(.+) = \?", q.stem):
                expr = m.group(1)
                expr = re.sub(r"\|(-?\d+)\|", r"abs(\1)", expr)
                expr = re.sub(r"-(\d)([²³⁴])", r"-(\1\2)", expr)  # -2² 是 -(2²)
                for k, v in sup.items():
                    expr = expr.replace(k, v)
                self.assertEqual(int(right), eval(expr), q.stem)
            elif m := re.fullmatch(r"解方程：(.+) = (-?\d+)，x = \?", q.stem):
                x = int(right)
                left = re.sub(r"(\d)x", r"\1*x", m.group(1)).replace("x", f"({x})")
                self.assertEqual(eval(left), int(m.group(2)), q.stem)
            elif m := re.fullmatch(r"解方程组：(.+)，(.+)", q.stem):
                x, y = map(int, re.findall(r"-?\d+", right))
                for eq in (m.group(1), m.group(2)):
                    lhs, rhs = eq.split(" = ")
                    lhs = re.sub(r"(\d)([xy])", r"\1*\2", lhs).replace("x", f"({x})").replace("y", f"({y})")
                    self.assertEqual(eval(lhs), int(rhs), q.stem)
            else:
                continue
            checked += 1
        self.assertGreater(checked, 500)


class GrundschulMatheTest(unittest.TestCase):
    def test_four_distinct_non_negative_options_for_every_grade(self):
        gen = quiz.GrundschulMathe(random.Random(5))
        for difficulty in quiz.DIFFICULTIES:
            for grade in (1, 2, 3, 4):
                for _ in range(300):
                    q = gen.generate(difficulty, grade)
                    self.assertEqual(len(set(q.options)), 4, q.stem)
                    self.assertFalse(any(o.startswith("-") for o in q.options), q.stem)
                    self.assertEqual(q.difficulty, difficulty)

    def test_marked_answers_are_right(self):
        gen = quiz.GrundschulMathe(random.Random(6))
        checked = 0
        for i in range(3000):
            q = gen.generate(random.Random(i).choice(list(quiz.DIFFICULTIES)), 4)
            right = q.options[q.answer]
            if m := re.fullmatch(r"([\d.() +−·:]+) = \?", q.stem):
                expr = m.group(1).replace(".", "").replace("−", "-").replace("·", "*")
                if ":" in expr:
                    a, b = map(int, expr.split(":"))
                    want = f"{a // b} Rest {a % b}" if a % b else quiz.de_num(a // b)
                    self.assertEqual(right, want, q.stem)
                else:
                    self.assertEqual(right, quiz.de_num(eval(expr)), q.stem)
            elif m := re.fullmatch(r"Runde ([\d.]+) auf (\w+)\.", q.stem):
                n = int(m.group(1).replace(".", ""))
                place = {"Zehner": 10, "Hunderter": 100, "Tausender": 1000}[m.group(2)]
                self.assertEqual(right, quiz.de_num((n + place // 2) // place * place), q.stem)
            elif m := re.search(r"hat (\d+) €.*für (\d+) € und .* für (\d+) €", q.stem):
                b, p1, p2 = map(int, m.groups())
                self.assertEqual(right, f"{b - p1 - p2} €", q.stem)
            else:
                continue
            checked += 1
        self.assertGreater(checked, 1500)


class GermanBankTest(unittest.TestCase):
    def test_bank_files_are_valid(self):
        bank = quiz.load_bank(quiz.DE_BANK_DIR)
        self.assertGreater(len(bank), 120)
        senior = quiz.load_bank(quiz.DE8_BANK_DIR)
        self.assertEqual({q.subject for q in bank + senior} - {"challenge"}, set(quiz.LANGUAGES["de"]["subjects"]))
        self.assertEqual(len({q.id for q in bank}), len(bank))
        for q in bank:
            self.assertEqual(len(set(q.options)), 4, q.stem)
            if q.subject == "challenge":
                continue
            self.assertIn(q.grade, (8, 9) if q.subject in ("franzoesisch", "englisch_alltag") else (1, 2, 3, 4, 5))

    def test_bank_passes_checker(self):
        from tools.check_bank import check_bank
        problems, total = check_bank(quiz.DE_BANK_DIR)
        self.assertEqual(problems, [])
        self.assertGreater(total, 500)

    @unittest.skipUnless(shutil.which("node"), "需要 node 检查页面脚本语法")
    def test_quiz_page_script_parses(self):
        page = (Path(quiz.__file__).resolve().parent.parent / "assets" / "quiz.html").read_text(encoding="utf-8")
        script = page[page.index("<script>") + len("<script>"):page.rindex("</script>")]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "quiz.js"
            path.write_text(script, encoding="utf-8")
            r = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_hint_goes_out_before_answering_and_more_after(self):
        with tempfile.TemporaryDirectory() as d:
            item = {"id": "h1", "subject": "deutsch", "difficulty": "easy", "grade": 2, "type": "choice",
                    "stem": "?", "options": ["a", "b", "c", "d"], "answer": "A",
                    "hint": "Denk nach.", "explanation": "Weil.", "more": "Noch etwas."}
            (Path(d) / "deutsch.json").write_text(json.dumps([item]), encoding="utf-8")
            engine = quiz.QuizEngine(quiz.Rules(language="de", grade=4, subjects=["deutsch"]), d,
                                     rng=random.Random(1))
            q = engine.next_question("easy")
            public = q.public("de")
            self.assertEqual(public["hint"], "Denk nach.")
            self.assertNotIn("more", public)
            engine.pending[q.id] = (q, time.time() - 10)
            r = engine.answer(q.id, 0, 0, 0)
            self.assertEqual((r["explanation"], r["more"]), ("Weil.", "Noch etwas."))

    def test_engine_speaks_german_and_reloads_changed_bank(self):
        with tempfile.TemporaryDirectory() as d:
            item = {"id": "x1", "subject": "deutsch", "difficulty": "easy", "grade": 2, "type": "choice",
                    "stem": "Alt?", "options": ["a", "b", "c", "d"], "answer": "B"}
            path = Path(d) / "deutsch.json"
            path.write_text(json.dumps([item]), encoding="utf-8")
            rules = quiz.Rules(language="de", grade=4, subjects=["deutsch"])
            engine = quiz.QuizEngine(rules, d, rng=random.Random(1))
            self.assertEqual(engine.next_question("easy").stem, "Alt?")
            item.update(id="x2", stem="Neu?")
            path.write_text(json.dumps([item]), encoding="utf-8")
            q = engine.next_question("easy")
            self.assertEqual(q.stem, "Neu?")
            self.assertEqual(q.public("de")["subject"], "Deutsch")
            r = engine.answer(q.id, 0, 0, 0)
            self.assertTrue(r["message"].startswith("Leider falsch"))

    def test_config_switches_language(self):
        cfg = configparser.ConfigParser()
        cfg.read_dict({"quiz": {"language": "de"}})
        rules = quiz.Rules.from_config(cfg)
        self.assertEqual((rules.language, rules.grade), ("de", 4))
        self.assertEqual(rules.subjects, ["mathe", "deutsch", "sachunterricht", "englisch", "franzoesisch", "englisch_alltag", "chinesisch",
                                          "physik", "chemie", "biologie", "geographie", "geschichte",
                                          "gemeinschaftskunde", "wettbewerb", "lesen", "lesen_englisch",
                                          "lesen_chinesisch"])

    def test_language_subjects_ignore_primary_grade_limit(self):
        rules = quiz.Rules(language="de", grade=4, subjects=["franzoesisch", "englisch_alltag", "chinesisch",
                                          "physik", "chemie", "biologie", "geographie", "geschichte",
                                          "gemeinschaftskunde", "wettbewerb"])
        engine = quiz.QuizEngine(rules, rng=random.Random(1))
        self.assertEqual(len(engine.static), 300)


class RulesTest(unittest.TestCase):
    rules = quiz.Rules()
    easy = quiz.Question("e", "english", "easy", "", ["a", "b", "c", "d"], 0)
    hard = quiz.Question("h", "math", "hard", "", ["a", "b", "c", "d"], 0)

    def test_reward_by_difficulty_and_daily_cap(self):
        self.assertEqual(quiz.evaluate(self.rules, self.hard, True, 10, 0, 0)[0], 8)
        self.assertEqual(quiz.evaluate(self.rules, self.hard, True, 10, 57, 0)[0], 3)
        self.assertEqual(quiz.evaluate(self.rules, self.hard, True, 10, 60, 0)[0], 0)

    def test_too_fast_earns_nothing(self):
        self.assertEqual(quiz.evaluate(self.rules, self.easy, True, 1, 0, 0)[0], 0)

    def test_no_pause_removes_all_waits(self):
        rules = quiz.Rules(no_pause=True)
        self.assertGreater(quiz.evaluate(rules, self.easy, True, 0.2, 0, 0)[0], 0)
        engine = quiz.QuizEngine(rules, rng=random.Random(3))
        for _ in range(4):
            q = engine.next_question("medium")
            engine.answer(q.id, (q.answer + 1) % 4, 0, 0)
        self.assertEqual(engine.cooling_down(), 0)
        q = engine.next_question("medium")
        self.assertEqual(engine.skip(q.id, 10)["wait"], 0)
        self.assertEqual(engine.reading_wait(), 0)

    def test_only_easy_wrong_is_penalized_down_to_floor(self):
        self.assertEqual(quiz.evaluate(self.rules, self.hard, False, 10, 0, 0)[0], -4)  # 难题扣一半
        self.assertEqual(quiz.evaluate(self.rules, self.easy, False, 10, 0, 0)[0], -4)  # 简单题扣双倍
        self.assertEqual(quiz.evaluate(self.rules, self.easy, False, 10, 0, -29)[0], -1)
        self.assertEqual(quiz.evaluate(self.rules, self.easy, False, 10, 0, -30)[0], 0)


class EngineTest(unittest.TestCase):
    @unittest.skipUnless(quiz.DEFAULT_BANK_DIR.is_dir(), "中文题库（刷题解锁 App）不在本机")
    def test_app_bank_is_loaded_as_choice_questions(self):
        bank = quiz.load_bank(quiz.DEFAULT_BANK_DIR)
        self.assertGreater(len(bank), 40)
        for q in bank:
            self.assertEqual(len(q.options), 4)
            self.assertIn(q.answer, range(4))

    def test_answer_once_and_cooldown_after_three_wrong(self):
        engine = quiz.QuizEngine(quiz.Rules(), rng=random.Random(3))
        for _ in range(3):
            q = engine.next_question("medium")
            r = engine.answer(q.id, (q.answer + 1) % 4, 0, 0)
            self.assertFalse(r["correct"])
            self.assertIn("error", engine.answer(q.id, q.answer, 0, 0))  # 同一题不能再答
        self.assertGreater(r["cooldown"], 0)
        q = engine.next_question("medium")
        self.assertIn("error", engine.answer(q.id, q.answer, 0, 0))

    def test_public_question_hides_answer(self):
        q = quiz.QuizEngine(quiz.Rules()).next_question("easy").public()
        self.assertNotIn("answer", q)
        self.assertNotIn("explanation", q)


class FakeRouter:
    def __init__(self):
        self.blocked = {}

    def find(self, mac):
        return {"name": "TV", "ip": "192.0.2.25", "mac": mac, "online": True}

    def set_blocked(self, ip, blocked):
        self.blocked[ip] = blocked

    def find_all(self, mac):
        return [self.find(mac)]

    def set_blocked_all(self, mac, blocked):
        self.set_blocked("192.0.2.25", blocked)
        return ["192.0.2.25"]


def make_cfg():
    cfg = configparser.ConfigParser()
    cfg.read_string("""
[fritzbox]
address = fritz.box
user = u
password = p
[devices]
tv = 02:00:00:00:00:40
[limits]
daily_minutes = 60
track = tv
[quiz]
enabled = true
port = 0
""")
    return cfg


class WatcherQuizTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.object(daemon, "STATE", Path(self.tmp.name) / "usage.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        self.router = FakeRouter()
        self.watcher = daemon.Watcher(make_cfg(), self.router)

    def over_limit(self, minutes=61):
        state = daemon.load_state()
        state["minutes"]["tv"] = minutes
        daemon.save_state(state)
        return state

    def test_locks_when_time_is_up_and_unlocks_after_enough_correct_answers(self):
        state = self.over_limit()
        self.watcher.update_lock(state)
        daemon.save_state(state)
        self.assertTrue(state["tv_locked"])
        self.assertTrue(self.router.blocked["192.0.2.25"])

        # 答对一道困难题 +8 分钟：余额 -1 → 7，立即解锁并恢复上网
        q = self.watcher.engine.next_question("hard")
        self.watcher.engine.pending[q.id] = (q, time.time() - 10)
        r = self.watcher.quiz_answer(q.id, q.answer)
        self.assertTrue(r["correct"])
        self.assertEqual(r["state"]["remaining"], 7)
        self.assertFalse(r["state"]["locked"])
        self.assertFalse(self.router.blocked["192.0.2.25"])
        self.assertEqual(daemon.load_state()["quiz"]["earned"], 8)

    def test_switch_minutes_found_under_its_other_router_name(self):
        cfg = make_cfg()
        cfg.set("devices", "switch", "02:00:00:AA:BB:CC")
        cfg.set("limits", "track", "switch")
        router = FakeRouter()
        router.find = lambda mac: {"name": "PC-192-168-178-86", "ip": "192.0.2.86", "mac": mac, "online": True}
        router.list_devices = lambda: [
            {"name": "PC-192-168-178-86", "ip": "192.0.2.86", "mac": "02:11:11:AA:BB:CC", "online": True},
            {"name": "Kid-Switch", "ip": "192.0.2.66", "mac": "06:22:22:AA:BB:CC", "online": False},
            {"name": "Parent-iPad", "ip": "192.0.2.92", "mac": "06:22:22:DD:EE:FF", "online": True},
        ]
        w = daemon.Watcher(cfg, router)
        w.web.online_minutes_today = lambda: {"Kid-Switch": 17, "Parent-iPad": 236}
        state = daemon.load_state()
        w.tick(state)
        # 用 Kid-Switch 名下的真实上网时长，而不是「在线就算在用」；家长的 iPad 不算
        self.assertEqual(state["minutes"], {"switch": 17})

    def test_quiz_requests_answer_quickly_while_router_is_slow(self):
        import threading

        def slow_measure():
            time.sleep(2)  # 路由器 / FRITZ!Box 很慢
            return {"tv": ("inc", 1)}

        self.watcher.measure = slow_measure
        t = threading.Thread(target=self.watcher.cycle)
        t.start()
        time.sleep(0.3)
        start = time.time()
        self.watcher.quiz_state()
        self.watcher.quiz_question("easy")
        self.assertLess(time.time() - start, 0.5, "答题页请求被慢的路由器查询卡住了")
        t.join()
        self.assertEqual(daemon.load_state()["minutes"]["tv"], 1)

    def test_yesterdays_block_is_lifted_on_a_new_day(self):
        self.watcher.locked = True
        state = daemon.load_state()  # 新的一天：tv_locked 为 False
        self.watcher.update_lock(state)
        self.assertFalse(self.router.blocked["192.0.2.25"])

    def test_http_api_end_to_end(self):
        self.over_limit()
        server = start_quiz_server(self.watcher, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(path, body=None):
            req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if path.startswith("/api") else raw

        self.assertIn("答题解锁", call("/quiz"))
        self.assertEqual(call("/api/state")["remaining"], -1)
        q = call("/api/question", {"difficulty": "easy"})
        self.assertEqual(len(q["options"]), 4)
        r = call("/api/answer", {"id": q["id"], "choice": 0})
        self.assertIn("message", r)
        self.assertIn("state", r)
        before = self.watcher.last_heartbeat
        call("/api/heartbeat", {})
        self.assertGreater(self.watcher.last_heartbeat, before)


class ScoringTests(unittest.TestCase):
    def test_fractional_reward_without_cap(self):
        rules = quiz.Rules(language="de", reward={"easy": 0.5, "medium": 1, "hard": 2}, daily_earn_cap=0, penalty_easy=0.5)
        q = mock.Mock(difficulty="easy", passage="", id="x")
        delta, message = quiz.evaluate(rules, q, True, 10, 9999, 0)
        self.assertEqual(delta, 0.5)
        self.assertIn("30 Sekunden", message)
        self.assertEqual(quiz.evaluate(rules, q, False, 10, 0, 5)[0], -1)

    def test_wrong_overrides(self):
        import configparser
        cfg = configparser.ConfigParser()
        cfg.read_dict({"quiz": {"reward_easy": "0.16667", "reward_medium": "0.33333", "reward_hard": "0.66667",
                                "wrong_easy": "0.66667", "wrong_medium": "0.5", "wrong_hard": "0.33333"}})
        rules = quiz.Rules.from_config(cfg)
        for d, r, w in (("easy", 0.16667, 0.66667), ("medium", 0.33333, 0.5), ("hard", 0.66667, 0.33333)):
            q = mock.Mock(difficulty=d, passage="", id="x")
            self.assertEqual(quiz.points(rules, q), (r, w))


class VideoTests(unittest.TestCase):
    def setUp(self):
        import homecontrol.daemon as d
        self.d = d
        self.real_videos = d.VIDEOS
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(d, "STATE", Path(tmp.name) / "usage.json")
        p.start()
        self.addCleanup(p.stop)
        videos = Path(tmp.name) / "v.json"
        videos.write_text(json.dumps([{"id": "a", "title": "A", "seconds": 600}, {"id": "b", "title": "B", "seconds": 1500}]), encoding="utf-8")
        p = mock.patch.object(d, "VIDEOS", videos)
        p.start()
        self.addCleanup(p.stop)
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read_string("[fritzbox]\naddress=x\nuser=u\npassword=p\n[devices]\ntv=00\n[limits]\ntrack=tv\n[quiz]\nenabled=true\ntv_app=X.Y\ndaily_video_minutes=30\n")
        self.w = d.Watcher(cfg, mock.Mock())
        self.w.tv = mock.Mock()
        self.w._tv = lambda: self.w.tv
        self.w._set_tv_internet = mock.Mock(return_value=True)
        self.w.locked = True
        s = d.load_state()
        s["tv_locked"] = True
        d.save_state(s)

    def test_only_listed_video_opens_network(self):
        self.assertIn("error", self.w.video_start("evil"))
        self.w._set_tv_internet.assert_not_called()
        self.assertTrue(self.w.video_start("a")["ok"])
        self.w._set_tv_internet.assert_called_once_with(False)

    def test_repeat_start_charges_once(self):
        self.w.video_start("a")
        self.w.video_start("a")
        self.assertEqual(self.d.load_state()["video_seconds"], 600)

    def test_thumb_only_for_listed_video_and_cached(self):
        self.assertIsNone(self.w.video_thumb("../evil"))
        reply = mock.MagicMock()
        reply.__enter__.return_value.read.return_value = b"jpg"
        with mock.patch("urllib.request.urlopen", return_value=reply) as get:
            self.assertEqual(self.w.video_thumb("a"), b"jpg")
            self.assertEqual(self.w.video_thumb("a"), b"jpg")
        get.assert_called_once()

    def test_seen_videos_reported(self):
        self.w.video_start("a")
        self.assertEqual(self.w.quiz_videos()["seen"], ["a"])

    def test_quiz_page_time_is_not_tv_time(self):
        self.w.web = mock.Mock()
        self.w.web.online_minutes_today.return_value = {}
        self.w.tv.power_state.return_value = "on"
        self.w.heartbeat()
        self.assertNotIn(self.w.tv_name, self.w.measure())
        self.w.quiz_seen = 0
        self.w.tv.casting.return_value = False
        self.assertEqual(self.w.measure()[self.w.tv_name], ("inc", 1))
        self.w.tv.casting.return_value = True  # 家长投屏不算看电视
        self.assertNotIn(self.w.tv_name, self.w.measure())

    def test_daily_video_limit(self):
        self.w.video_start("a")
        self.assertIn("error", self.w.video_start("b"))
        self.assertEqual([v["id"] for v in self.w.quiz_videos()["videos"]], ["a"])

    def test_expiry_blocks_and_reopens_quiz(self):
        self.w.video_start("a")
        self.w.tv.power_state.return_value = "on"
        self.w.tv.app_visible.return_value = True
        self.w.video_until = 1
        self.w.check_video()
        self.w._set_tv_internet.assert_called_with(True)
        self.assertEqual(self.w.video_until, 0)
        self.w.tv.launch_app.assert_called_once()

    def test_leaving_app_ends_video(self):
        self.w.video_start("a")
        self.w.video_started = 0
        self.w.tv.app_visible.return_value = False
        self.w.check_video()
        self.w.check_video()
        self.assertTrue(self.w.video_until)  # 一两次不算离开
        self.w.check_video()
        self.w._set_tv_internet.assert_called_with(True)
        self.assertEqual(self.w.video_until, 0)

    def test_finished_video_stays_on_page_for_quiz(self):
        self.w.video_start("a")
        self.w.video_stop(stay=True)
        self.w.tv.power_state.return_value = "on"
        self.w.check_video()
        self.w._set_tv_internet.assert_called_with(True)
        self.w.tv.close_app.assert_not_called()
        self.assertEqual(self.w.video_until, 0)

    def test_video_quizzes_are_well_formed(self):
        videos = json.loads(Path(self.real_videos).read_text(encoding="utf-8"))
        quizzes = [q for v in videos for q in v.get("quiz", [])]
        self.assertGreaterEqual(len(quizzes), 6)
        for q in quizzes:
            self.assertEqual(len(set(q["options"])), 4)
            self.assertIn(q["answer"], range(4))

    def test_failed_block_retries(self):
        self.w.video_start("a")
        self.w.video_until = 1
        self.w._set_tv_internet.return_value = False
        self.w.check_video()
        self.assertEqual(self.w.video_until, 1)


class GestureServerTests(unittest.TestCase):
    def setUp(self):
        host = mock.Mock(quiz_lang="de")
        host.quiz_state.return_value = {}
        self.server = start_quiz_server(host, 0)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.addCleanup(self.server.shutdown)
        QuizHandler.last_heartbeat = 0
        QuizHandler.gesture = (None, 0)

    def get(self, path):
        with urllib.request.urlopen(self.base + path) as r:
            return r.read()

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(), method="POST")
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def test_camera_only_active_while_quiz_page_beats(self):
        self.assertFalse(json.loads(self.get("/api/gesture"))["active"])
        self.post("/api/heartbeat", {})
        self.assertTrue(json.loads(self.get("/api/gesture"))["active"])

    def test_gesture_reaches_tv_and_expires(self):
        self.post("/api/gesture", {"fingers": 3})
        self.assertEqual(json.loads(self.get("/api/gesture"))["fingers"], 3)
        QuizHandler.gesture = (3, time.time() - 5)
        self.assertIsNone(json.loads(self.get("/api/gesture"))["fingers"])

    def test_hand_files_served_and_no_escape(self):
        self.assertIn(b"getUserMedia", self.get("/hand/"))
        self.assertGreater(len(self.get("/hand/hand_landmarker.task")), 1000000)
        for bad in ("/hand/../quiz.html", "/hand/..%2fquiz.html", "/hand/../../config.local.ini"):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1])
            conn.request("GET", bad)
            self.assertEqual(conn.getresponse().status, 404, bad)

    @unittest.skipUnless(shutil.which("node"), "需要 node")
    def test_count_fingers(self):
        js = Path(quiz.__file__).resolve().parent.parent / "assets" / "hand" / "fingers.js"
        # 手掌朝上：手腕在原点，每根手指 关节 y=1..4（x 分开）；弯曲时指尖缩回
        script = """
const count = require(process.argv[1]);
function hand(open) {
  const p = Array(21).fill({x: 0, y: 0});
  const xs = {1: -2, 5: -1, 9: 0, 13: 1, 17: 2};
  [1, 5, 9, 13, 17].forEach((b, i) => {
    const on = open[i], x = xs[b];
    if (b === 1) { p[1] = {x: -0.8, y: 0.5}; p[2] = {x: -1.2, y: 0.8}; p[3] = {x: -1.5, y: 1};
      p[4] = on ? {x: -2.2, y: 1.2} : {x: -0.3, y: 1.2}; return; }
    p[b] = {x, y: 2}; p[b + 1] = {x, y: 3};
    p[b + 2] = on ? {x, y: 4} : {x, y: 2.8}; p[b + 3] = on ? {x, y: 5} : {x, y: 2.2};
  });
  return p;
}
const pointing = hand([0,1,0,0,0]);
if (count.readGesture(pointing) !== 12 || count.readGesture(hand([1,1,1,1,1])) !== 5 || count.readGesture(hand([0,1,1,0,0])) !== 0) process.exit(3);
console.log([[0,0,0,0,0],[0,1,0,0,0],[0,1,1,0,0],[0,1,1,1,0],[0,1,1,1,1],[1,1,1,1,1]].map(o => count(hand(o))).join());
"""
        r = subprocess.run(["node", "-e", script, str(js)], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "0,1,2,3,4,5", r.stderr)


if __name__ == "__main__":
    unittest.main()


class RepeatRuleTest(unittest.TestCase):
    def test_repeat_rewards_penalties_and_retire(self):
        import tempfile
        from homecontrol.quiz import QuizEngine, Rules
        with tempfile.TemporaryDirectory() as d:
            e = QuizEngine(Rules(), stats_path=Path(d) / "s.json")
            e.rules.min_answer_seconds = 0
            q = e.next_question("hard")
            full = e.rules.reward["hard"]

            def ask(correct):
                e.pending[q.id] = (q, 0)
                choice = q.answer if correct else (q.answer + 1) % len(q.options)
                return e.answer(q.id, choice, 0, 100)
            self.assertEqual(ask(True)["delta"], full)
            self.assertEqual(ask(False)["delta"], -full / 2)  # 难题答错扣一半
            r = ask(False)
            self.assertEqual(r["delta"], -full / 2)        # 第 3 次也一样，只提示是第几次
            self.assertIn("3", r["message"])
            r = ask(True)
            self.assertEqual(r["delta"], full / 4)         # 第 4 次答对 1/4
            self.assertIn("1/4", r["message"])
            ask(True)
            self.assertFalse(e.retired(q.id))
            ask(True)                                     # 连续答对 3 次
            self.assertTrue(e.retired(q.id))
            self.assertTrue(QuizEngine(Rules(), stats_path=Path(d) / "s.json").retired(q.id))


class ReadingSkipPenaltyTest(unittest.TestCase):
    def test_medium_hard_penalties_reading_and_skip(self):
        from homecontrol.quiz import QuizEngine, Rules, Question, evaluate
        rules = Rules(language="de", grade=4, daily_earn_cap=0, reward={"easy": 1, "medium": 2, "hard": 4},
                      penalty_medium=1, penalty_hard=2, subjects=["lesen"])
        mid = Question("m", "mathe", "medium", "s", ["a", "b"], 0)
        hard = Question("h", "mathe", "hard", "s", ["a", "b"], 0)
        self.assertEqual(evaluate(rules, mid, False, 10, 0, 50)[0], -2)
        self.assertEqual(evaluate(rules, hard, False, 10, 0, 50)[0], -2)
        self.assertEqual(evaluate(rules, hard, True, 10, 0, 50)[0], 4)
        e = QuizEngine(rules)
        q1 = e.next_question("easy")
        self.assertTrue(q1.passage and q1.id.endswith("-1"))
        self.assertEqual(evaluate(rules, q1, False, 999, 0, 50)[0], -2)
        q2 = e.next_question("hard")
        self.assertEqual((q2.group, q2.passage), (q1.group, q1.passage))
        self.assertTrue(q2.id.endswith("-2"))
        self.assertEqual(evaluate(rules, q2, True, 10, 0, 50)[0], 2)
        r = e.skip(q2.id, 50)
        self.assertTrue(r["skipped"] and r["wait"] >= 12 and r["delta"] == 0)  # 阅读小题的扣分先记着
        self.assertEqual(e.held, [(False, -1)])  # 扣一道简单题的分值，整篇答完再算
        self.assertIn("error", e.next_question("medium"))
        e.read_until = 0
        self.assertTrue(e.next_question("medium").id.endswith("-3"))


class ParentPauseTest(VideoTests):
    def test_pause_stops_counting_and_resume(self):
        self.w.web = mock.Mock()
        self.w.web.online_minutes_today.return_value = {}
        self.w.tv.power_state.return_value = "on"
        self.w.tv.casting.return_value = False
        self.w.quiz_seen = 0
        self.assertIn(self.w.tv_name, self.w.measure())
        s = self.w.parent_pause(30)
        self.assertTrue(self.w.paused() and 29 <= s["pausedFor"] <= 30)
        self.assertNotIn(self.w.tv_name, self.w.measure())
        self.w.parent_pause(0)
        self.assertFalse(self.w.paused())


class ForcedVideoTest(VideoTests):
    def test_forced_video_plays_on_youtube_and_cannot_be_skipped(self):
        import threading as th
        d = self.d
        v = {"id": "yt1", "title": "Pyramiden", "channel": "Woozle Goozle", "seconds": 120}
        self.w.since_video, self.w.next_video_after = 5, 4
        with mock.patch.object(d.ytpick, "pick", return_value=v), \
                mock.patch.object(th.Thread, "start", lambda t: t.run()), \
                mock.patch("homecontrol.ytlounge.watch", side_effect=lambda ip, until, cb: (cb("other"), cb("yt1"))):
            r = self.w.quiz_question("medium")
        self.assertTrue(self.w.video_confirmed)  # 换成别的视频会被改回，放了必看视频才算
        self.assertEqual(r["video"]["title"], "Pyramiden")
        self.w._set_tv_internet.assert_called_once_with(False)          # 锁着：先开网
        self.assertEqual(self.w.tv.play_youtube.call_args_list, [mock.call("yt1")] * 2)
        self.assertTrue(self.w.quiz_state()["forcedVideo"])
        self.assertEqual(self.w.quiz_question("medium"), {"video": r["video"]})  # 回答题页也还是要先看视频
        self.assertNotIn(self.w.tv_name, self.w.measure())                # 看视频不算看电视
        # 中途离开 YouTube：重新打开同一个视频
        self.w.video_started = 0
        self.w.tv.power_state.return_value = "on"
        self.w.tv.youtube_visible.return_value = False
        for _ in range(d.VIDEO_AWAY_CHECKS):
            self.w.check_video()
        self.assertEqual(self.w.tv.play_youtube.call_count, 3)
        self.assertEqual(self.w.video_mode, "youtube")
        # 时间到：断网，关 YouTube，回答题应用
        self.w.video_until = 1
        with mock.patch.object(d.time, "sleep"):
            self.w.check_video()
        self.assertIsNone(self.w.video_mode)
        self.w._set_tv_internet.assert_any_call(True)
        q = d.load_state()["quiz"]
        self.assertEqual((q.get("bonus"), q["earned"]), (2, 0))  # 看完奖励 2 分钟，单独记，不算答题成绩
        self.w.tv.close_youtube.assert_called_once()
        self.w.tv.launch_app.assert_called_with("X.Y")
        self.assertEqual(d.load_state()["forced_videos"], 1)


class FocusSubjectTest(unittest.TestCase):
    def test_reading_is_about_eighty_percent_of_questions(self):
        import random as _r
        from homecontrol.quiz import QuizEngine, Rules
        rules = Rules(grade=4, subjects=["mathe", "deutsch", "lesen"], focus_subject="lesen", focus_share=0.8)
        bank = Path(__file__).resolve().parent.parent / "assets" / "quiz_bank_de"
        e = QuizEngine(rules, str(bank), rng=_r.Random(1))
        n = reading = 0
        for _ in range(600):
            q = e.next_question("medium")
            if isinstance(q, dict):
                continue
            e.pending.pop(q.id, None)
            e.read_until = 0
            n += 1
            reading += q.subject == "lesen"
        self.assertTrue(0.7 < reading / n < 0.9, reading / n)


class ReadingTotalTest(unittest.TestCase):
    def test_reading_score_is_given_only_after_the_last_sub_question(self):
        import random as _r
        from homecontrol.quiz import QuizEngine, Rules
        rules = Rules(grade=4, subjects=["lesen"], min_answer_seconds=0, reading_speed=1e9)
        bank = Path(__file__).resolve().parent.parent / "assets" / "quiz_bank_de"
        e = QuizEngine(rules, str(bank), rng=_r.Random(3))
        deltas = []
        q = e.next_question("medium")
        n = len(e.queue) + 1
        for i in range(n):
            wrong = (q.answer + 1) % 4 if i == 0 else q.answer  # 第 1 小题故意答错
            r = e.answer(q.id, wrong, 0, 10)
            deltas.append(r["delta"])
            e.read_until = e.cooldown_until = 0
            if i < n - 1:
                q = e.next_question("medium")
                self.assertEqual(q.group, e.held and q.group)
        self.assertEqual(deltas[:-1], [0] * (n - 1))
        self.assertEqual(deltas[-1], rules.reward_reading * (n - 1) - rules.reward_reading)
        self.assertEqual(e.held, [])


class ChallengeTest(unittest.TestCase):
    def test_challenge_share_and_penalty(self):
        import json, tempfile, pathlib
        d = pathlib.Path(tempfile.mkdtemp())
        c = {"id": "de-chal-x-1", "subject": "challenge", "difficulty": "hard", "grade": 10, "type": "choice",
             "stem": "2+2?", "options": ["4", "5", "6", "7"], "answer": "A", "explanation": "4"}
        (d / "challenge.json").write_text(json.dumps([c]), encoding="utf-8")
        rules = quiz.Rules(language="de", challenge_share=1.0, challenge_wrong=20, min_balance=-100, no_pause=True)
        e = quiz.QuizEngine(rules, str(d), rng=random.Random(1))
        q = e.next_question("easy")
        self.assertEqual(q.id, "de-chal-x-1")
        self.assertIn("20 Minuten", q.stem)
        self.assertEqual(e.answer(q.id, 1, 0, 0)["delta"], -20)
        q = e.next_question("easy")
        self.assertEqual(e.skip(q.id, 0)["delta"], -20)
        e.read_until = 0
        q = e.next_question("easy")
        self.assertAlmostEqual(e.answer(q.id, 0, 0, 0)["delta"], rules.reward["hard"])
        e2 = quiz.QuizEngine(quiz.Rules(language="de"), str(d), rng=random.Random(1))
        self.assertNotEqual(e2.next_question("easy").subject, "challenge")


class GradeFiveTest(unittest.TestCase):
    def test_grades_5_and_6_still_have_questions(self):
        from homecontrol.quiz import QuizEngine, Rules
        for g in (5, 6):
            e = QuizEngine(Rules(grade=g, harder=True, language="de", subjects=["deutsch", "lesen_englisch"]))
            self.assertGreater(len(e.static), 50)
            self.assertEqual({q.grade for q in e.static}, {4})
        self.assertTrue(QuizEngine(Rules(grade=8, language="de", subjects=["deutsch"])).static)
