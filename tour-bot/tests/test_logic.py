import asyncio
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase

from bot.config import Content
from bot.database import Database, Lead
from bot.excursion_data import bounded_number, example_text, format_group, next_weekday, parse_date
from bot.links import Entry, deep_link, parse_entry


class InputTests(TestCase):
    def test_entry_sources_and_invalid_payloads(self):
        content = Content.load()
        self.assertEqual(parse_entry(None, content.scenarios), Entry())
        self.assertEqual(len(content.links), 5)
        for payload in content.links:
            self.assertEqual(parse_entry(payload, content.scenarios), Entry("excursions", payload))
            self.assertEqual(deep_link("KMVDemoBot", payload), f"https://t.me/KMVDemoBot?start={payload}")
        self.assertEqual(parse_entry("transfer_kmv", content.scenarios), Entry("transfer", "transfer_kmv"))
        for payload in ("excursions_", "missing", "excursions два", "excursions_" + "x" * 54):
            self.assertTrue(parse_entry(payload, content.scenarios).invalid)

    def test_custom_dates_weekends_and_boundaries(self):
        friday = date(2026, 11, 27)
        self.assertEqual(next_weekday(friday, 5), date(2026, 11, 28))
        self.assertEqual(next_weekday(friday, 6), date(2026, 11, 29))
        self.assertEqual(next_weekday(date(2026, 11, 28), 5), date(2026, 12, 5))
        self.assertEqual(parse_date("29.2.2028", friday), date(2028, 2, 29))
        for value in ("31.11.2026", "29.2.2027", "26.11.2026", "2026-11-29", "11/29/2026"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_date(value, friday)

    def test_group_validation_and_example_contacts(self):
        self.assertEqual(format_group(2, 1), "2 взрослых, 1 ребёнок")
        self.assertEqual(format_group(0, 12), "12 детей")
        self.assertEqual(bounded_number("50", 5, 50), 50)
        for value in ("51", "4", "3.5", "²"):
            with self.assertRaises(ValueError):
                bounded_number(value, 5, 50)
        for value in ("+7 (999) 123-45-67", "@privateuser", "person@example.org"):
            with self.assertRaises(ValueError):
                example_text(value, 100)

    def test_catalog_photos_are_jpegs_with_attribution(self):
        for route in Content.load().routes.values():
            with self.subTest(route=route.id):
                self.assertTrue(route.photo_path.read_bytes().startswith(b"\xff\xd8\xff"))
                self.assertTrue(route.credit)
                self.assertTrue(route.source.startswith("https://commons.wikimedia.org/"))
                self.assertTrue(route.license_url.startswith("https://creativecommons.org/"))


class DatabaseTests(IsolatedAsyncioTestCase):
    async def test_parallel_claim_and_durable_statistics(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "demo.sqlite3"
            database = Database(path)
            await database.initialize()
            lead = Lead("one", "excursions_sochi", "Тест", "Проект", "Сочи", "Туризм",
                        "Подбор маршрута", "@test_user", "")
            outcomes = await asyncio.gather(*(database.claim_lead(lead) for _ in range(5)))
            self.assertEqual(outcomes.count("claimed"), 1)
            self.assertEqual(outcomes.count("sending"), 4)
            await asyncio.gather(*(database.record(lead.source, "launch") for _ in range(8)))
            await asyncio.gather(*(database.finish_lead(lead, "sent", 123) for _ in range(3)))

            reopened = Database(path)
            await reopened.initialize()
            self.assertEqual(await reopened.claim_lead(lead), "sent")
            self.assertEqual(await reopened.stats(), {lead.source: {"launch": 8, "lead_sent": 1}})
            record = (await reopened.recent_leads())[0]
            self.assertEqual((record["contact"], record["message_id"]), ("@test_user", 123))
