from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import uuid
import webbrowser
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from html import unescape
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
import tkinter as tk
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
FILES_DIR = DATA_DIR / "applications"
JSON_PATH = DATA_DIR / "applications.json"
LOG_PATH = DATA_DIR / "application_log.txt"

STATUS_COLORS = {
    "submitted": "#cfe3ff",
    "progressing": "#ffe2b8",
    "unknown": "#ffe2b8",
    "offer": "#d8f3dc",
    "rejected": "#ffd6d6",
}

FILTER_OPTIONS = {
    "All": None,
    "Past 7 days": 7,
    "Past 2 weeks": 14,
    "Past 30 days": 30,
    "Past 3 months": 90,
}


@dataclass
class JobApplication:
    id: str
    company: str
    job_title: str
    job_link: str
    applied_date: str
    status: str
    additional_details: str
    resume_path: str
    cover_letter_path: str
    folder_path: str
    created_at: str
    extracted_from_link: bool


def ensure_storage() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    if not JSON_PATH.exists():
        JSON_PATH.write_text("[]", encoding="utf-8")
    if not LOG_PATH.exists():
        LOG_PATH.write_text("", encoding="utf-8")


def sanitize_piece(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip()).strip("._-")
    return cleaned[:80] or fallback


def load_applications() -> list[JobApplication]:
    ensure_storage()
    raw_items = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    return [JobApplication(**item) for item in raw_items]


def save_applications(applications: list[JobApplication]) -> None:
    ensure_storage()
    payload = [asdict(application) for application in applications]
    JSON_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def append_log(application: JobApplication) -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = (
        f"[{timestamp}] Applied on {application.applied_date}: "
        f"{application.company} | {application.job_title} | {application.status} | "
        f"{application.job_link} | folder={application.folder_path}\n"
    )
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(line)


def append_status_update_log(application: JobApplication, previous_status: str) -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = (
        f"[{timestamp}] Status updated: {application.company} | {application.job_title} | "
        f"{previous_status} -> {application.status}\n"
    )
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(line)


def copy_optional_file(source_path: str, destination_dir: Path) -> str:
    if not source_path:
        return ""
    source = Path(source_path)
    if not source.exists():
        return ""
    destination = destination_dir / source.name
    if source.resolve() == destination.resolve():
        return str(destination)
    shutil.copy2(source, destination)
    return str(destination)


def open_path(path_value: str) -> None:
    if not path_value:
        return
    target = Path(path_value)
    if not target.exists():
        messagebox.showerror("Missing file", f"Could not find:\n{target}")
        return

    system = platform.system()
    try:
        if system == "Windows":
            subprocess.Popen(["explorer", str(target)])
        elif system == "Darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except OSError as exc:
        messagebox.showerror("Open failed", str(exc))


def strip_tags(value: str) -> str:
    value = re.sub(r"<script.*?</script>", " ", value, flags=re.IGNORECASE | re.DOTALL)
    value = re.sub(r"<style.*?</style>", " ", value, flags=re.IGNORECASE | re.DOTALL)
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", unescape(value)).strip()


def extract_meta_tag(html: str, key: str, value: str) -> str:
    pattern = (
        rf'<meta[^>]+{key}=["\']{re.escape(value)}["\'][^>]+content=["\'](.*?)["\']'
        rf'|<meta[^>]+content=["\'](.*?)["\'][^>]+{key}=["\']{re.escape(value)}["\']'
    )
    match = re.search(pattern, html, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return unescape(next(group for group in match.groups() if group))


def first_json_object(value: str) -> dict | None:
    decoder = json.JSONDecoder()
    for index, char in enumerate(value):
        if char not in "[{":
            continue
        try:
            obj, _ = decoder.raw_decode(value[index:])
            return obj
        except json.JSONDecodeError:
            continue
    return None


def extract_json_ld_metadata(html: str) -> tuple[str, str]:
    scripts = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    for script in scripts:
        parsed = first_json_object(unescape(script.strip()))
        if parsed is None:
            continue
        title, company = inspect_json_ld_node(parsed)
        if title or company:
            return title, company
    return "", ""


def inspect_json_ld_node(node: object) -> tuple[str, str]:
    if isinstance(node, list):
        for item in node:
            title, company = inspect_json_ld_node(item)
            if title or company:
                return title, company
        return "", ""

    if not isinstance(node, dict):
        return "", ""

    node_type = str(node.get("@type", "")).lower()
    if node_type in {"jobposting", "posting"} or "jobposting" in node_type:
        title = str(node.get("title", "")).strip()
        hiring_org = node.get("hiringOrganization", {})
        if isinstance(hiring_org, dict):
            company = str(hiring_org.get("name", "")).strip()
        else:
            company = str(hiring_org).strip()
        return title, company

    for value in node.values():
        title, company = inspect_json_ld_node(value)
        if title or company:
            return title, company
    return "", ""


def split_title_and_company(candidate: str) -> tuple[str, str]:
    separators = [" at ", " - ", " | ", " — ", " – ", " / "]
    cleaned = re.sub(r"\s+", " ", candidate).strip(" -|/")
    for separator in separators:
        if separator not in cleaned:
            continue
        left, right = cleaned.split(separator, 1)
        left = left.strip()
        right = right.strip()
        if left and right:
            return left, right
    return cleaned, ""


def fallback_company_from_url(url: str) -> str:
    host = urlparse(url).netloc.lower().replace("www.", "")
    if not host:
        return ""
    parts = [part for part in host.split(".") if part and part not in {"com", "org", "net", "jobs"}]
    return parts[0].replace("-", " ").title() if parts else ""


def extract_job_metadata(url: str) -> tuple[str, str]:
    request = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            )
        },
    )

    with urlopen(request, timeout=10) as response:
        html = response.read().decode("utf-8", errors="ignore")

    json_title, json_company = extract_json_ld_metadata(html)
    if json_title and json_company:
        return json_title, json_company

    title = extract_meta_tag(html, "property", "og:title")
    if not title:
        title = extract_meta_tag(html, "name", "twitter:title")
    if not title:
        match = re.search(r"<title>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL)
        if match:
            title = strip_tags(match.group(1))

    company = (
        extract_meta_tag(html, "property", "og:site_name")
        or extract_meta_tag(html, "name", "application-name")
    )

    title_guess, company_guess = split_title_and_company(title)
    title = title_guess or title
    company = company_guess or company

    if not company:
        description = (
            extract_meta_tag(html, "name", "description")
            or extract_meta_tag(html, "property", "og:description")
        )
        match = re.search(r"\bat\s+([A-Z][A-Za-z0-9&.,' -]{1,60})", description)
        if match:
            company = match.group(1).strip(" .,-")

    if not company:
        company = fallback_company_from_url(url)

    return title.strip(), company.strip()


class ApplicationDialog(tk.Toplevel):
    def __init__(self, master: "JobTrackerApp", application: JobApplication | None = None) -> None:
        super().__init__(master)
        self.master_app = master
        self.application = application
        self.is_edit = application is not None
        self.title("Edit Job Application" if self.is_edit else "Add Job Application")
        self.geometry("620x560")
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        self.resume_path = tk.StringVar(value=application.resume_path if application else "")
        self.cover_letter_path = tk.StringVar(value=application.cover_letter_path if application else "")
        self.job_link = tk.StringVar(value=application.job_link if application else "")
        self.company = tk.StringVar(value=application.company if application else "")
        self.job_title = tk.StringVar(value=application.job_title if application else "")
        self.extracted_from_link = application.extracted_from_link if application else False

        self._build()

    def _build(self) -> None:
        container = ttk.Frame(self, padding=16)
        container.pack(fill="both", expand=True)
        container.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(container, text="Resume *").grid(row=row, column=0, sticky="w", pady=6)
        ttk.Entry(container, textvariable=self.resume_path).grid(row=row, column=1, sticky="ew", pady=6)
        ttk.Button(container, text="Browse", command=self.pick_resume).grid(row=row, column=2, padx=(8, 0))

        row += 1
        ttk.Label(container, text="Cover letter").grid(row=row, column=0, sticky="w", pady=6)
        ttk.Entry(container, textvariable=self.cover_letter_path).grid(row=row, column=1, sticky="ew", pady=6)
        ttk.Button(container, text="Browse", command=self.pick_cover_letter).grid(row=row, column=2, padx=(8, 0))

        row += 1
        ttk.Label(container, text="Job link *").grid(row=row, column=0, sticky="w", pady=6)
        ttk.Entry(container, textvariable=self.job_link).grid(row=row, column=1, sticky="ew", pady=6)
        ttk.Button(container, text="Extract", command=self.extract_from_link).grid(row=row, column=2, padx=(8, 0))

        row += 1
        ttk.Label(container, text="Company *").grid(row=row, column=0, sticky="w", pady=6)
        ttk.Entry(container, textvariable=self.company).grid(row=row, column=1, columnspan=2, sticky="ew", pady=6)

        row += 1
        ttk.Label(container, text="Job title *").grid(row=row, column=0, sticky="w", pady=6)
        ttk.Entry(container, textvariable=self.job_title).grid(row=row, column=1, columnspan=2, sticky="ew", pady=6)

        row += 1
        ttk.Label(container, text="Additional details").grid(row=row, column=0, sticky="nw", pady=6)
        self.details_text = scrolledtext.ScrolledText(container, height=12, wrap="word")
        self.details_text.grid(row=row, column=1, columnspan=2, sticky="nsew", pady=6)
        if self.application and self.application.additional_details:
            self.details_text.insert("1.0", self.application.additional_details)
        container.rowconfigure(row, weight=1)

        row += 1
        note = (
            "Applied date is added automatically when you save. "
            "New applications always start as submitted, and you can change the status later from the row details."
        )
        ttk.Label(container, text=note, foreground="#555555", wraplength=540).grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(8, 12)
        )

        row += 1
        button_row = ttk.Frame(container)
        button_row.grid(row=row, column=0, columnspan=3, sticky="e")
        ttk.Button(button_row, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        button_label = "Save Changes" if self.is_edit else "Save"
        ttk.Button(button_row, text=button_label, command=self.save).pack(side="right")

    def pick_resume(self) -> None:
        chosen = filedialog.askopenfilename(title="Select resume")
        if chosen:
            self.resume_path.set(chosen)

    def pick_cover_letter(self) -> None:
        chosen = filedialog.askopenfilename(title="Select cover letter")
        if chosen:
            self.cover_letter_path.set(chosen)

    def extract_from_link(self) -> None:
        link = self.job_link.get().strip()
        if not link:
            messagebox.showwarning("Missing link", "Add a job link first.")
            return

        try:
            title, company = extract_job_metadata(link)
        except (HTTPError, URLError, TimeoutError, ValueError) as exc:
            messagebox.showwarning(
                "Could not extract",
                f"I could not extract the job info from that page.\n\nYou can still type it manually.\n\n{exc}",
            )
            return
        except Exception as exc:  # pragma: no cover - defensive GUI feedback
            messagebox.showwarning(
                "Could not extract",
                f"That page could not be parsed automatically.\n\nYou can still type it manually.\n\n{exc}",
            )
            return

        if title:
            self.job_title.set(title)
        if company:
            self.company.set(company)

        self.extracted_from_link = bool(title or company)
        if title or company:
            messagebox.showinfo("Extracted", "Filled in the job title and company from the link.")
        else:
            messagebox.showwarning(
                "No details found",
                "The page loaded, but I could not confidently find the company or title. You can type them in manually.",
            )

    def save(self) -> None:
        resume = self.resume_path.get().strip()
        link = self.job_link.get().strip()
        company = self.company.get().strip()
        job_title = self.job_title.get().strip()

        if not resume:
            messagebox.showerror("Missing resume", "Please choose a resume file.")
            return
        if not Path(resume).exists():
            messagebox.showerror("Missing resume", "The selected resume file no longer exists.")
            return
        if not link:
            messagebox.showerror("Missing link", "Please add the job link.")
            return
        if link and (not company or not job_title):
            try:
                extracted_title, extracted_company = extract_job_metadata(link)
            except Exception:
                extracted_title, extracted_company = "", ""
            company = company or extracted_company.strip()
            job_title = job_title or extracted_title.strip()
            if company:
                self.company.set(company)
            if job_title:
                self.job_title.set(job_title)
        if not company:
            messagebox.showerror("Missing company", "Please enter the company name.")
            return
        if not job_title:
            messagebox.showerror("Missing job title", "Please enter the job title.")
            return

        if self.is_edit and self.application is not None:
            self.master_app.update_application_details(
                application_id=self.application.id,
                resume_path=resume,
                cover_letter_path=self.cover_letter_path.get().strip(),
                job_link=link,
                company=company,
                job_title=job_title,
                additional_details=self.details_text.get("1.0", "end").strip(),
                extracted_from_link=self.extracted_from_link,
            )
        else:
            application = self.master_app.create_application_record(
                resume_path=resume,
                cover_letter_path=self.cover_letter_path.get().strip(),
                job_link=link,
                company=company,
                job_title=job_title,
                additional_details=self.details_text.get("1.0", "end").strip(),
                extracted_from_link=self.extracted_from_link,
            )
            self.master_app.add_application(application)
        self.destroy()


class JobTrackerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        ensure_storage()
        self.title("Job Application Tracker")
        self.geometry("1120x760")
        self.minsize(900, 600)
        self.configure(bg="#f4f1ea")

        self.filter_var = tk.StringVar(value="All")
        self.applications = self._sorted_applications(load_applications())
        self.expanded_ids: set[str] = set()

        self._configure_style()
        self._build_layout()
        self.refresh_list()

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("Root.TFrame", background="#f4f1ea")
        style.configure("Card.TFrame", background="#fffaf2")
        style.configure("Header.TLabel", background="#f4f1ea", font=("Helvetica", 22, "bold"), foreground="#1f1f1f")
        style.configure("Subtle.TLabel", background="#f4f1ea", foreground="#5b5b5b")
        style.configure("CardTitle.TLabel", font=("Helvetica", 14, "bold"), foreground="#171717")
        style.configure("CardBody.TLabel", background="#fffaf2", foreground="#303030", wraplength=920)
        style.configure("Filter.TButton", padding=(10, 6))

    def _build_layout(self) -> None:
        root = ttk.Frame(self, padding=18, style="Root.TFrame")
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        top = ttk.Frame(root, style="Root.TFrame")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        top.columnconfigure(1, weight=1)

        ttk.Label(top, text="Job Applications", style="Header.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(top, text="+ Add Application", command=self.open_add_dialog).grid(row=0, column=2, sticky="e")

        filter_row = ttk.Frame(top, style="Root.TFrame")
        filter_row.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        ttk.Label(filter_row, text="Show:", style="Subtle.TLabel").pack(side="left")
        filter_box = ttk.Combobox(
            filter_row,
            textvariable=self.filter_var,
            values=list(FILTER_OPTIONS.keys()),
            state="readonly",
            width=18,
        )
        filter_box.pack(side="left", padx=(8, 0))
        filter_box.bind("<<ComboboxSelected>>", lambda _event: self.refresh_list())
        ttk.Label(
            filter_row,
            text="Blue = submitted, orange = progressing/unknown, green = offer, red = rejected",
            style="Subtle.TLabel",
        ).pack(side="left", padx=(16, 0))

        list_container = ttk.Frame(root, style="Root.TFrame")
        list_container.grid(row=1, column=0, sticky="nsew")
        list_container.rowconfigure(0, weight=1)
        list_container.columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            list_container,
            background="#f4f1ea",
            highlightthickness=0,
            bd=0,
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")

        scrollbar = ttk.Scrollbar(list_container, orient="vertical", command=self.canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scrollbar.set)

        self.cards_frame = ttk.Frame(self.canvas, style="Root.TFrame")
        self.canvas_window = self.canvas.create_window((0, 0), window=self.cards_frame, anchor="nw")

        self.cards_frame.bind("<Configure>", self._on_frame_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _on_frame_configure(self, _event: tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self.canvas_window, width=event.width)

    def _on_mousewheel(self, event: tk.Event) -> None:
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def open_add_dialog(self) -> None:
        ApplicationDialog(self)

    def open_edit_dialog(self, application_id: str) -> None:
        application = self.get_application(application_id)
        if application is None:
            messagebox.showerror("Missing application", "That application could not be found.")
            return
        ApplicationDialog(self, application)

    def create_application_record(
        self,
        *,
        resume_path: str,
        cover_letter_path: str,
        job_link: str,
        company: str,
        job_title: str,
        additional_details: str,
        extracted_from_link: bool,
    ) -> JobApplication:
        applied_date = date.today().isoformat()
        created_at = datetime.now().isoformat(timespec="seconds")

        company_slug = sanitize_piece(company, "company")
        title_slug = sanitize_piece(job_title, "job")
        unique_slug = sanitize_piece(f"{applied_date}_{uuid.uuid4().hex[:8]}", "entry")
        destination_dir = FILES_DIR / company_slug / f"{title_slug}_{unique_slug}"
        destination_dir.mkdir(parents=True, exist_ok=True)

        saved_resume = copy_optional_file(resume_path, destination_dir)
        saved_cover = copy_optional_file(cover_letter_path, destination_dir)

        return JobApplication(
            id=uuid.uuid4().hex,
            company=company,
            job_title=job_title,
            job_link=job_link,
            applied_date=applied_date,
            status="submitted",
            additional_details=additional_details,
            resume_path=saved_resume,
            cover_letter_path=saved_cover,
            folder_path=str(destination_dir),
            created_at=created_at,
            extracted_from_link=extracted_from_link,
        )

    def get_application(self, application_id: str) -> JobApplication | None:
        for application in self.applications:
            if application.id == application_id:
                return application
        return None

    def add_application(self, application: JobApplication) -> None:
        self.applications.append(application)
        self.applications = self._sorted_applications(self.applications)
        save_applications(self.applications)
        append_log(application)
        self.expanded_ids.add(application.id)
        self.refresh_list()
        messagebox.showinfo("Saved", "Application added and files saved to its company/job folder.")

    def update_application_details(
        self,
        *,
        application_id: str,
        resume_path: str,
        cover_letter_path: str,
        job_link: str,
        company: str,
        job_title: str,
        additional_details: str,
        extracted_from_link: bool,
    ) -> None:
        application = self.get_application(application_id)
        if application is None:
            return

        destination_dir = Path(application.folder_path)
        destination_dir.mkdir(parents=True, exist_ok=True)

        application.company = company
        application.job_title = job_title
        application.job_link = job_link
        application.additional_details = additional_details
        application.extracted_from_link = extracted_from_link
        application.resume_path = copy_optional_file(resume_path, destination_dir) or application.resume_path

        if cover_letter_path:
            application.cover_letter_path = copy_optional_file(cover_letter_path, destination_dir) or application.cover_letter_path
        else:
            application.cover_letter_path = ""

        save_applications(self.applications)
        self.refresh_list()
        messagebox.showinfo("Saved", "Application details updated.")

    def update_application_status(self, application_id: str, new_status: str) -> None:
        if new_status not in STATUS_COLORS:
            new_status = "unknown"

        for application in self.applications:
            if application.id != application_id:
                continue
            previous_status = application.status
            if previous_status == new_status:
                return
            application.status = new_status
            save_applications(self.applications)
            append_status_update_log(application, previous_status)
            self.refresh_list()
            return

    def _sorted_applications(self, applications: list[JobApplication]) -> list[JobApplication]:
        return sorted(applications, key=lambda item: (item.applied_date, item.created_at), reverse=True)

    def _passes_filter(self, application: JobApplication) -> bool:
        window = FILTER_OPTIONS.get(self.filter_var.get())
        if window is None:
            return True

        applied = datetime.strptime(application.applied_date, "%Y-%m-%d").date()
        cutoff = date.today() - timedelta(days=window)
        return applied >= cutoff

    def refresh_list(self) -> None:
        for child in self.cards_frame.winfo_children():
            child.destroy()

        visible = [application for application in self.applications if self._passes_filter(application)]
        if not visible:
            empty = ttk.Frame(self.cards_frame, padding=24, style="Card.TFrame")
            empty.pack(fill="x", pady=(0, 12))
            ttk.Label(
                empty,
                text="No job applications match this filter yet. Use + Add Application to create your first entry.",
                style="CardBody.TLabel",
                justify="left",
            ).pack(anchor="w")
            return

        for application in visible:
            self._render_card(application)

    def _render_card(self, application: JobApplication) -> None:
        expanded = application.id in self.expanded_ids
        bg = STATUS_COLORS.get(application.status, STATUS_COLORS["unknown"])

        outer = tk.Frame(self.cards_frame, bg="#f4f1ea", bd=0, highlightthickness=0)
        outer.pack(fill="x", pady=(0, 14))

        summary = tk.Frame(outer, bg=bg, padx=14, pady=12, cursor="hand2")
        summary.pack(fill="x")

        title_text = f"{application.company}  |  {application.job_title}"
        title = tk.Label(summary, text=title_text, bg=bg, fg="#171717", font=("Helvetica", 14, "bold"), anchor="w")
        title.grid(row=0, column=0, sticky="w")

        date_text = f"Applied: {application.applied_date}"
        date_label = tk.Label(summary, text=date_text, bg=bg, fg="#303030", font=("Helvetica", 11), anchor="e")
        date_label.grid(row=0, column=1, sticky="e", padx=(12, 0))

        edit_button = ttk.Button(
            summary,
            text="✎",
            width=3,
            command=lambda app_id=application.id: self.open_edit_dialog(app_id),
        )
        edit_button.grid(row=0, column=2, sticky="e", padx=(10, 0))

        status_text = application.status.title()
        status_label = tk.Label(summary, text=status_text, bg=bg, fg="#303030", font=("Helvetica", 11, "bold"))
        status_label.grid(row=1, column=0, sticky="w", pady=(8, 0))

        expand_text = "Click to collapse" if expanded else "Click to expand"
        expand_label = tk.Label(summary, text=expand_text, bg=bg, fg="#555555", font=("Helvetica", 10))
        expand_label.grid(row=1, column=1, sticky="e", pady=(8, 0), padx=(12, 0))

        summary.columnconfigure(0, weight=1)

        widgets = [summary, title, date_label, status_label, expand_label]
        for widget in widgets:
            widget.bind("<Button-1>", lambda _event, app_id=application.id: self.toggle_card(app_id))

        if expanded:
            details = tk.Frame(outer, bg="#fffaf2", padx=16, pady=14)
            details.pack(fill="x")

            link_label = tk.Label(details, text="Job link:", bg="#fffaf2", fg="#171717", font=("Helvetica", 11, "bold"))
            link_label.grid(row=0, column=0, sticky="nw")
            link_actions = ttk.Frame(details)
            link_actions.grid(row=0, column=1, sticky="w")
            ttk.Button(link_actions, text="Open job posting", command=lambda: webbrowser.open(application.job_link)).pack(
                side="left"
            )
            tk.Label(
                details,
                text=application.job_link,
                bg="#fffaf2",
                fg="#444444",
                justify="left",
                wraplength=820,
                anchor="w",
            ).grid(row=1, column=1, sticky="w", pady=(6, 0))

            row = 2
            tk.Label(details, text="Status:", bg="#fffaf2", fg="#171717", font=("Helvetica", 11, "bold")).grid(
                row=row, column=0, sticky="nw", pady=(10, 0)
            )
            status_controls = ttk.Frame(details)
            status_controls.grid(row=row, column=1, sticky="w", pady=(10, 0))
            status_var = tk.StringVar(value=application.status)
            status_box = ttk.Combobox(
                status_controls,
                textvariable=status_var,
                values=["submitted", "progressing", "unknown", "offer", "rejected"],
                width=14,
                state="readonly",
            )
            status_box.pack(side="left")
            ttk.Button(
                status_controls,
                text="Save status",
                command=lambda app_id=application.id, variable=status_var: self.update_application_status(
                    app_id, variable.get().strip().lower()
                ),
            ).pack(side="left", padx=(8, 0))

            row += 1
            if application.additional_details:
                tk.Label(
                    details,
                    text="Details:",
                    bg="#fffaf2",
                    fg="#171717",
                    font=("Helvetica", 11, "bold"),
                    anchor="nw",
                ).grid(row=row, column=0, sticky="nw", pady=(10, 0))
                tk.Label(
                    details,
                    text=application.additional_details,
                    bg="#fffaf2",
                    fg="#303030",
                    justify="left",
                    wraplength=820,
                    anchor="w",
                ).grid(row=row, column=1, sticky="w", pady=(10, 0))
                row += 1

            tk.Label(details, text="Saved files:", bg="#fffaf2", fg="#171717", font=("Helvetica", 11, "bold")).grid(
                row=row, column=0, sticky="nw", pady=(10, 0)
            )
            file_actions = ttk.Frame(details)
            file_actions.grid(row=row, column=1, sticky="w", pady=(10, 0))
            ttk.Button(file_actions, text="Open folder", command=lambda: open_path(application.folder_path)).pack(
                side="left"
            )
            if application.resume_path:
                ttk.Button(
                    file_actions, text="Open resume", command=lambda: open_path(application.resume_path)
                ).pack(side="left", padx=(8, 0))
            if application.cover_letter_path:
                ttk.Button(
                    file_actions,
                    text="Open cover letter",
                    command=lambda: open_path(application.cover_letter_path),
                ).pack(side="left", padx=(8, 0))

            row += 1
            tk.Label(details, text="Folder path:", bg="#fffaf2", fg="#171717", font=("Helvetica", 11, "bold")).grid(
                row=row, column=0, sticky="nw", pady=(10, 0)
            )
            tk.Label(
                details,
                text=application.folder_path,
                bg="#fffaf2",
                fg="#303030",
                justify="left",
                wraplength=820,
                anchor="w",
            ).grid(row=row, column=1, sticky="w", pady=(10, 0))

            details.columnconfigure(1, weight=1)

    def toggle_card(self, application_id: str) -> None:
        if application_id in self.expanded_ids:
            self.expanded_ids.remove(application_id)
        else:
            self.expanded_ids.add(application_id)
        self.refresh_list()


def main() -> int:
    app = JobTrackerApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
