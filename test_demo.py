import unittest
from unittest.mock import AsyncMock
from datetime import datetime
from booking import connect, respond, MSK
from main import remind, render


class Demo(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.now = int(datetime(2026,12,14,9,30,tzinfo=MSK).timestamp())
        self.t = self.now + 1800

    def go(self, action, uid=1):
        return respond(self.db, uid, action, self.now)

    def test_flow(self):
        action = "home"
        for expected in ["services","team:cut","day:cut:a","time:cut:a:20261214",
                         f"review:cut:a:{self.t}", f"book:cut:a:{self.t}","desk:1","ok:1"]:
            _, rows = self.go(action)
            action = rows[0][0][1]
            self.assertEqual(expected, action)
        self.assertIn("подтверждена", self.go(action)[0])
        self.assertIn("подтверждена", self.go("no:1")[0])
        self.assertIn("Отменить визит", self.go("ask:1")[0])
        self.assertIn("отменил", self.go("cancel:1")[0])
        self.assertIn("Ожидает", self.go(f"book:cut:a:{self.t}")[0])

    def test_isolation(self):
        self.go(f"book:cut:a:{self.t}")
        self.assertIn("недоступна", self.go("ok:1",2)[0])
        self.assertIn("Ожидает", self.go("desk:1")[0])
        self.assertIn("Ожидает", self.go(f"book:cut:a:{self.t}",2)[0])
        self.assertIn("отклонил", self.go("no:1")[0])

    def test_overlap(self):
        self.go(f"book:both:a:{self.t}")
        for offset in (0,1800,3600):
            self.assertIn("недоступно", self.go(f"book:cut:a:{self.t+offset}")[0])
        self.assertIn("Ожидает", self.go(f"book:cut:a:{self.t+5400}")[0])

    def test_schedule(self):
        for ts in (self.now, self.t+1, self.t+8*3600, self.t+7*86400):
            self.assertIn("недоступно", self.go(f"book:both:m:{ts}")[0])
        self.assertIn("Ожидает", self.go(f"book:beard:m:{self.t+8*3600+1800}")[0])
        self.assertTrue(render(self.db,1,"home")["reply_markup"].inline_keyboard)

    async def test_reminder(self):
        bot = AsyncMock()
        self.go(f"book:cut:a:{self.t}")
        await remind(bot,self.db,self.now)
        bot.send_message.assert_not_called()
        self.go("ok:1")
        await remind(bot,self.db,self.now)
        await remind(bot,self.db,self.now)
        bot.send_message.assert_awaited_once()
        await remind(bot,self.db,self.now+172800)
        self.assertFalse(self.db.execute("SELECT * FROM visits").fetchall())
