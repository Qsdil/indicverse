"""OCR engines for the tests of the job. The settings name them as tests.ocr.fake_engines:name."""

from app.modules.ocr.engines import EngineError, OcrLine, OcrResult


class FakeEngine:
    version = "1"

    def __init__(self, name, cleanup_profile, text="", error=None):
        self.name = name
        self.cleanup_profile = cleanup_profile
        self.text = text
        self.error = error
        self.images = []

    def read(self, image_path):
        self.images.append(image_path.read_bytes())
        if self.error is not None:
            raise self.error
        if not self.text:
            return OcrResult("", 0.0, [])
        return OcrResult(self.text, 0.9, [OcrLine(self.text, 0.9, (1, 2, 3, 4))])


a = FakeEngine("fake_a", "a", "कर्म a")
b = FakeEngine("fake_b", "b", "कर्म b")
blank_a = FakeEngine("blank_a", "a")
blank_b = FakeEngine("blank_b", "b")
not_an_engine = "text"
wrong_profile = FakeEngine("wrong_profile", "c")
broken = FakeEngine("broken", "a", "x", EngineError("Tesseract cannot read the page."))
