"""PDF Desk: offline PDF editor, visual e-sign and scanned-look export."""
import io, sys, random
from pathlib import Path
import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageChops
from PySide6.QtCore import Qt, QRect, QPoint, QSize, QBuffer, QByteArray, Signal
from PySide6.QtGui import QAction, QImage, QPixmap, QPainter, QPen, QColor, QIcon
from PySide6.QtWidgets import *


def scan_page(page, o, dpi, seed):
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if o["gray"]:
        im = im.convert("L").convert("RGB")
    im = ImageEnhance.Contrast(im).enhance(o["contrast"] / 100)
    im = ImageEnhance.Brightness(im).enhance(o["brightness"] / 100)
    y = o["yellow"] / 100
    if y:
        tone = (255, int(255 - 25 * y), int(255 - 80 * y))
        im = ImageChops.multiply(im, Image.new("RGB", im.size, tone))
    if o["blur"]:
        im = im.filter(ImageFilter.GaussianBlur(o["blur"] / 100 * dpi / 100))
    rng = np.random.default_rng(seed)
    if o["noise"]:
        a = np.asarray(im, np.float32)
        a = a + rng.normal(0, o["noise"] / 3, a.shape[:2])[..., None]
        im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    angle = rng.uniform(-1, 1) * o["tilt"] / 10
    return im.rotate(angle, Image.BICUBIC, fillcolor=(245, 245, 242))


def to_pixmap(im):
    im = im.convert("RGB")
    q = QImage(im.tobytes(), im.width, im.height, im.width * 3, QImage.Format_RGB888)
    return QPixmap.fromImage(q.copy())


class PageView(QLabel):
    """Shows one page; drag a box (or click) to apply the current tool."""
    picked = Signal(QRect)

    def __init__(self):
        super().__init__()
        self.start = self.end = None
        self.setAlignment(Qt.AlignTop | Qt.AlignLeft)

    def mousePressEvent(self, e):
        self.start = self.end = e.position().toPoint()

    def mouseMoveEvent(self, e):
        self.end = e.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, e):
        if self.start is not None:
            r = QRect(self.start, e.position().toPoint()).normalized()
            self.start = None
            self.update()
            self.picked.emit(r)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.start is not None:
            p = QPainter(self)
            p.setPen(QPen(QColor("#1769aa"), 1, Qt.DashLine))
            p.drawRect(QRect(self.start, self.end).normalized())


class SignPad(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Draw your signature")
        self.img = QImage(600, 220, QImage.Format_ARGB32)
        self.img.fill(Qt.transparent)
        self.last, self.used = None, False
        self.pad = QLabel()
        self.pad.setStyleSheet("background:white;border:1px solid #999")
        self.pad.setFixedSize(600, 220)
        self.pad.mousePressEvent = lambda e: setattr(self, "last", e.position().toPoint())
        self.pad.mouseMoveEvent = self.draw
        self.pad.setPixmap(QPixmap.fromImage(self.img))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.pad)
        lay.addWidget(bb)

    def draw(self, e):
        now = e.position().toPoint()
        p = QPainter(self.img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#10247a"), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(self.last, now)
        p.end()
        self.last, self.used = now, True
        self.pad.setPixmap(QPixmap.fromImage(self.img))

    def png(self):
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QBuffer.WriteOnly)
        self.img.save(buf, "PNG")
        im = Image.open(io.BytesIO(bytes(data)))
        out = io.BytesIO()
        im.crop(im.getbbox()).save(out, "PNG")
        return out.getvalue()


class ScanDialog(QDialog):
    SLIDERS = [("tilt", "Tilt", 0, 30, 6), ("blur", "Blur", 0, 100, 30),
               ("noise", "Noise", 0, 100, 20), ("yellow", "Yellowish", 0, 100, 10),
               ("brightness", "Brightness", 60, 140, 100),
               ("contrast", "Contrast", 60, 160, 110)]

    def __init__(self, parent, doc, pno):
        super().__init__(parent)
        self.setWindowTitle("Scanned look")
        self.doc, self.pno, self.seed = doc, pno, random.randrange(10**6)
        form = QFormLayout()
        self.gray = QCheckBox("Grayscale")
        self.gray.setChecked(True)
        self.gray.toggled.connect(self.preview)
        form.addRow(self.gray)
        self.s = {}
        for key, label, lo, hi, val in self.SLIDERS:
            w = QSlider(Qt.Horizontal)
            w.setRange(lo, hi)
            w.setValue(val)
            w.setFixedWidth(200)
            w.valueChanged.connect(self.preview)
            self.s[key] = w
            form.addRow(label, w)
        self.dpi = QComboBox()
        self.dpi.addItems(["100", "150", "200", "300"])
        self.dpi.setCurrentText("150")
        form.addRow("Export DPI", self.dpi)
        b = QPushButton("Export scanned PDF...")
        b.clicked.connect(self.export)
        form.addRow(b)
        self.view = QLabel()
        lay = QHBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.view)
        self.preview()

    def options(self):
        o = {k: w.value() for k, w in self.s.items()}
        o["gray"] = self.gray.isChecked()
        return o

    def preview(self):
        im = scan_page(self.doc[self.pno], self.options(), 100, self.seed + self.pno)
        self.view.setPixmap(to_pixmap(im).scaled(520, 700, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export", "scanned.pdf", "PDF (*.pdf)")
        if not path:
            return
        out = fitz.open()
        try:
            for i, page in enumerate(self.doc):
                buf = io.BytesIO()
                scan_page(page, self.options(), int(self.dpi.currentText()), self.seed + i).save(buf, "JPEG", quality=80)
                new = out.new_page(width=page.rect.width, height=page.rect.height)
                new.insert_image(new.rect, stream=buf.getvalue())
                QApplication.processEvents()
            out.save(path, garbage=4, deflate=True)
            self.accept()
        except Exception as ex:
            QMessageBox.critical(self, "Export failed", str(ex))


class Main(QMainWindow):
    TOOLS = ["Select", "Add text", "Highlight", "Whiteout", "Redact", "Image", "Signature"]

    def __init__(self):
        super().__init__()
        self.resize(1200, 800)
        self.doc, self.path, self.pno, self.zoom = None, None, 0, 1.3
        self.history, self.sig, self.dirty = [], None, False
        self.thumbs = QListWidget()
        self.thumbs.setIconSize(QSize(120, 160))
        self.thumbs.setFixedWidth(170)
        self.thumbs.currentRowChanged.connect(self.goto)
        self.view = PageView()
        self.view.picked.connect(self.apply_tool)
        scroll = QScrollArea()
        scroll.setWidget(self.view)
        scroll.setWidgetResizable(True)
        body = QWidget()
        h = QHBoxLayout(body)
        h.addWidget(self.thumbs)
        h.addWidget(scroll)

        ribbon = QTabWidget()
        ribbon.setMaximumHeight(85)
        self.tool = "Select"
        groups = {
            "File": [("Open", self.open), ("Save", self.save), ("Save As", self.save_as),
                     ("Merge", self.merge), ("Undo", self.undo)],
            "Edit": [(t, lambda _=0, t=t: self.set_tool(t)) for t in self.TOOLS[:6]],
            "Pages": [("Rotate", self.rotate), ("Delete", self.delete), ("Move up", lambda: self.move_page(-1)),
                      ("Move down", lambda: self.move_page(1)), ("Extract", self.extract)],
            "Sign": [("Draw signature", self.draw_sig), ("Load signature image", self.load_sig),
                     ("Place signature", lambda: self.set_tool("Signature"))],
            "View": [("Zoom in", lambda: self.set_zoom(1.2)), ("Zoom out", lambda: self.set_zoom(1 / 1.2))],
            "Scan": [("Make it look scanned", self.scan)],
        }
        for name, buttons in groups.items():
            tab = QWidget()
            row = QHBoxLayout(tab)
            for text, fn in buttons:
                b = QPushButton(text)
                b.clicked.connect(lambda _=False, f=fn: self.guard(f))
                row.addWidget(b)
            row.addStretch()
            ribbon.addTab(tab, name)
        central = QWidget()
        v = QVBoxLayout(central)
        v.addWidget(ribbon)
        v.addWidget(body)
        self.setCentralWidget(central)
        self.setStyleSheet("QPushButton{padding:7px 14px} QTabBar::tab{padding:6px 18px}"
                           "QTabBar::tab:selected{border-bottom:3px solid #1769aa}")
        self.setWindowTitle("PDF Desk")
        self.statusBar().showMessage("File > Open to begin")

    def guard(self, fn):
        if self.doc is None and fn != self.open:
            return self.statusBar().showMessage("Open a file first")
        try:
            fn()
        except Exception as ex:
            QMessageBox.warning(self, "PDF Desk", str(ex))

    def load(self, path):
        data = Path(path).read_bytes()
        if not path.lower().endswith(".pdf"):
            data = fitz.open(path).convert_to_pdf()
        d = fitz.open("pdf", data)
        if d.needs_pass:
            pw, ok = QInputDialog.getText(self, "Password", "PDF password:", QLineEdit.Password)
            if not ok or not d.authenticate(pw):
                raise ValueError("Wrong or missing password")
        return d

    def pick_file(self, filt="Documents (*.pdf *.png *.jpg *.jpeg)"):
        return QFileDialog.getOpenFileName(self, "Open", "", filt)[0]

    def confirm_discard(self):
        return not self.dirty or QMessageBox.question(self, "PDF Desk", "Discard unsaved changes?") == QMessageBox.Yes

    def closeEvent(self, e):
        e.accept() if self.confirm_discard() else e.ignore()

    def open(self):
        if not self.confirm_discard():
            return
        p = self.pick_file()
        if p:
            self.doc = self.load(p)
            self.path = p if p.lower().endswith(".pdf") else None
            self.pno, self.history, self.dirty = 0, [], False
            self.refresh()

    def snapshot(self):
        self.history = self.history[-19:] + [self.doc.tobytes()]
        self.dirty = True

    def undo(self):
        if self.history:
            self.doc = fitz.open("pdf", self.history.pop())
            self.refresh()

    def refresh(self):
        self.pno = min(self.pno, len(self.doc) - 1)
        self.thumbs.blockSignals(True)
        self.thumbs.clear()
        for i, page in enumerate(self.doc):
            pm = QPixmap()
            pm.loadFromData(page.get_pixmap(dpi=24).tobytes("png"))
            self.thumbs.addItem(QListWidgetItem(QIcon(pm), str(i + 1)))
        self.thumbs.setCurrentRow(self.pno)
        self.thumbs.blockSignals(False)
        self.render()

    def render(self):
        pix = self.doc[self.pno].get_pixmap(matrix=fitz.Matrix(self.zoom, self.zoom))
        pm = QPixmap()
        pm.loadFromData(pix.tobytes("png"))
        self.view.setPixmap(pm)
        self.statusBar().showMessage(f"Page {self.pno + 1}/{len(self.doc)}  |  Tool: {self.tool}")

    def goto(self, i):
        if i >= 0:
            self.pno = i
            self.render()

    def set_tool(self, t):
        if t == "Signature" and not self.sig:
            self.draw_sig()
        self.tool = t
        self.render()

    def set_zoom(self, f):
        self.zoom = max(0.4, min(4, self.zoom * f))
        self.render()

    def apply_tool(self, r):
        if self.doc is None or self.tool == "Select":
            return
        page = self.doc[self.pno]
        z = self.zoom
        box = fitz.Rect(r.left() / z, r.top() / z, r.right() / z, r.bottom() / z) & page.rect
        click = r.width() < 5 or r.height() < 5
        rot = page.rotation
        if self.tool == "Add text":
            text, ok = QInputDialog.getMultiLineText(self, "Add text", "Text:")
            if ok and text:
                self.snapshot()
                at = fitz.Point(r.left() / z, r.top() / z + 12) * page.derotation_matrix
                page.insert_text(at, text, fontsize=12, rotate=rot)
                self.refresh()
            return
        if click:
            if self.tool not in ("Signature", "Image"):
                return
            x, y = r.left() / z, r.top() / z
            box = fitz.Rect(x, y, x + 150, y + 60)
        data = self.sig
        if self.tool == "Image":
            p = self.pick_file("Images (*.png *.jpg *.jpeg)")
            if not p:
                return
            data = Path(p).read_bytes()
        target = box * page.derotation_matrix
        self.snapshot()
        if self.tool == "Highlight":
            page.add_highlight_annot(target)
        elif self.tool == "Whiteout":
            page.draw_rect(target, color=(1, 1, 1), fill=(1, 1, 1))
        elif self.tool == "Redact":
            page.add_redact_annot(target, fill=(0, 0, 0))
            page.apply_redactions()
        else:
            page.insert_image(target, stream=data, rotate=rot)
        self.refresh()

    def draw_sig(self):
        d = SignPad(self)
        if d.exec() and d.used:
            self.sig, self.tool = d.png(), "Signature"
            self.render()

    def load_sig(self):
        p = self.pick_file("Images (*.png *.jpg *.jpeg)")
        if p:
            a = np.array(Image.open(p).convert("RGBA"))
            a[(a[..., :3] > 190).all(axis=2), 3] = 0  # white paper becomes transparent
            im = Image.fromarray(a)
            out = io.BytesIO()
            im.crop(im.getchannel("A").getbbox()).save(out, "PNG")
            self.sig, self.tool = out.getvalue(), "Signature"
            self.render()

    def rotate(self):
        self.snapshot()
        page = self.doc[self.pno]
        page.set_rotation((page.rotation + 90) % 360)
        self.refresh()

    def delete(self):
        if len(self.doc) > 1:
            self.snapshot()
            self.doc.delete_page(self.pno)
            self.refresh()

    def move_page(self, step):
        new = self.pno + step
        if 0 <= new < len(self.doc):
            self.snapshot()
            a = min(new, self.pno)
            self.doc.move_page(a + 1, a)
            self.pno = new
            self.refresh()

    def merge(self):
        p = self.pick_file()
        if p:
            other = self.load(p)
            self.snapshot()
            self.doc.insert_pdf(other)
            self.refresh()

    def extract(self):
        p, _ = QFileDialog.getSaveFileName(self, "Extract page", f"page_{self.pno + 1}.pdf", "PDF (*.pdf)")
        if p:
            out = fitz.open()
            out.insert_pdf(self.doc, from_page=self.pno, to_page=self.pno)
            out.save(p)

    def save(self):
        if not self.path:
            return self.save_as()
        Path(self.path).write_bytes(self.doc.tobytes(garbage=4, deflate=True))
        self.dirty = False
        self.statusBar().showMessage("Saved")

    def save_as(self):
        p, _ = QFileDialog.getSaveFileName(self, "Save PDF", "document.pdf", "PDF (*.pdf)")
        if p:
            self.path = p
            self.save()

    def scan(self):
        ScanDialog(self, self.doc, self.pno).exec()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Main()
    w.show()
    sys.exit(app.exec())
