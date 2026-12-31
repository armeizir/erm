from django.test import SimpleTestCase, TestCase

from risk.mrk_wa_book_progress import (
    augment_message,
    book_progress,
    compare_book,
    has_narrative,
    progress_lines,
)

from risk_book import test_profile_blocks as fixtures


class BookProgressFormattingTests(SimpleTestCase):

    def sample(self):
        return {
            "book_id": 1,
            "book_count": 1,
            "edition": "R0",
            "sections": 38,
            "required": 26,
            "required_codes": ["1.1","1.2"],
            "completed": 2,
            "reviewed": 1,
            "integrated": 1,
            "risks": 11,
            "assessed": 8,
            "justified": 0,
            "state": "draft",
        }

    def test_narrative_empty_html(self):
        self.assertFalse(has_narrative("<p><br></p>"))
        self.assertFalse(has_narrative("<p>&nbsp;</p>"))
        self.assertTrue(has_narrative("<p>Isi narasi</p>"))

    def test_insert_before_priorities(self):
        text = augment_message(
            "Ringkasan\n\n*Prioritas Perbaikan*\nLengkapi",
            self.sample(),
            "https://erm.plnbatam.com/admin/risk/",
            3500,
        )

        self.assertIn(
            "Progress Buku Profil Risiko 2027",text
        )

        self.assertIn("72,73%",text)
        self.assertIn("3,85%",text)

        self.assertLess(
            text.index("Progress Buku Profil Risiko"),
            text.index("Prioritas Perbaikan"),
        )

    def test_compare_same_book(self):
        before=self.sample()
        after={**before,"reviewed":2,"integrated":3}

        result=compare_book(before,after)

        self.assertIn("3,85%",result)
        self.assertIn("7,69%",result)
        self.assertIn("1 → 3",result)

    def test_baseline_and_edition_change(self):
        data=self.sample()

        self.assertIn(
            "baseline",compare_book(None,data)
        )

        self.assertIn(
            "baseline baru",
            compare_book(data,{**data,"book_id":2})
        )

    def test_no_book(self):
        text="\n".join(progress_lines({
            "book_id":None,
            "book_count":0,
        }))

        self.assertIn("Buku belum dibuat",text)

    def test_message_limit(self):
        base=(
            "Ringkasan\n*Prioritas Perbaikan*\n"
            + "\n".join(
                f"• R{i:02} | "+"x"*270
                for i in range(1,12)
            )
        )

        text=augment_message(
            base,self.sample(),
            "https://erm.plnbatam.com/admin/",
            3500
        )

        self.assertLessEqual(len(text),3500)
        self.assertIn("Progress Buku Profil Risiko",text)
        self.assertIn("Prioritas Perbaikan",text)


class BookProgressDataTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        fixtures.ProfileSnapshotTests.setUpTestData.__func__(cls)

    def test_actual_book_progress(self):
        before=book_progress(self.profile,[])

        self.assertEqual(before["sections"],38)
        self.assertEqual(before["required"],26)
        self.assertEqual(before["completed"],0)
        self.assertEqual(before["reviewed"],0)

        section=self.book.sections.filter(required=True).first()

        section.content="<p>Narasi pengujian</p>"
        section.reviewed=True

        section.save(
            update_fields=["content","reviewed"]
        )

        after=book_progress(self.profile,[])

        self.assertEqual(after["completed"],1)
        self.assertEqual(after["reviewed"],1)
        self.assertEqual(after["state"],"draft")
