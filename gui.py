"""Tkinter-мастер: 9 шагов SR-exp в одном окне."""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from . import audit, engine, report
from .steps import STEPS


class SrExpApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("SR-exp-no_batches — systematic review без батчей")
        self.geometry("1100x780")
        self.minsize(860, 600)

        self.state_path = engine.default_state_path()
        self.state: dict = engine.load_state(self.state_path)
        self.email_var = tk.StringVar(value=self.state.get("ncbi_email") or "sr-exp@localhost")
        self.title_max_var = tk.StringVar(value=str(self.state.get("title_max") or 300))
        self.title_batch_var = tk.StringVar(
            value=str(self.state.get("title_batch") or engine.DEFAULT_TITLE_BATCH)
        )
        self.abstract_batch_var = tk.StringVar(
            value=str(self.state.get("abstract_batch") or engine.DEFAULT_ABSTRACT_BATCH)
        )
        self.extract_batch_var = tk.StringVar(
            value=str(self.state.get("extract_batch") or engine.DEFAULT_EXTRACT_BATCH)
        )
        self.status_var = tk.StringVar(value="")
        self.batch_var = tk.StringVar(value="")
        self.step_index = 0

        self._build()
        self._show_step(0)
        self._refresh_status()

    # --- layout ---

    def _build(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        side = ttk.Frame(self, padding=8)
        side.grid(row=0, column=0, sticky="nsw")
        ttk.Label(side, text="Шаги", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        self.step_list = tk.Listbox(side, height=len(STEPS), width=36, exportselection=False)
        for s in STEPS:
            self.step_list.insert(tk.END, f"{s.number}. {s.title_ru}")
        self.step_list.pack(fill="y", pady=6)
        self.step_list.bind("<<ListboxSelect>>", self._on_list_select)

        ttk.Separator(side, orient="horizontal").pack(fill="x", pady=8)
        ttk.Label(side, text="NCBI email").pack(anchor="w")
        ttk.Entry(side, textvariable=self.email_var, width=34).pack(anchor="w")
        ttk.Label(side, text="Лимит заголовков").pack(anchor="w", pady=(6, 0))
        ttk.Entry(side, textvariable=self.title_max_var, width=10).pack(anchor="w")
        ttk.Label(side, text="Режим: no_batches (один промпт на шаг)").pack(
            anchor="w", pady=(6, 0)
        )

        ttk.Button(side, text="Сохранить состояние", command=self._save).pack(fill="x", pady=(12, 4))
        ttk.Button(side, text="Загрузить состояние…", command=self._load_dialog).pack(fill="x", pady=2)
        ttk.Button(side, text="Сбросить всё", command=self._reset).pack(fill="x", pady=2)

        main = ttk.Frame(self, padding=10)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)
        main.rowconfigure(5, weight=1)

        self.title_label = ttk.Label(main, text="", font=("TkDefaultFont", 14, "bold"))
        self.title_label.grid(row=0, column=0, sticky="w")

        self.hint_label = ttk.Label(main, text="", wraplength=780, justify="left")
        self.hint_label.grid(row=1, column=0, sticky="ew", pady=(4, 8))

        self.toolbar = ttk.Frame(main)
        self.toolbar.grid(row=2, column=0, sticky="ew")

        ttk.Label(main, text="Промпт / данные для модели").grid(row=3, column=0, sticky="w")
        # row 3 content area uses subframe for weight
        prompt_frame = ttk.Frame(main)
        prompt_frame.grid(row=3, column=0, sticky="nsew")
        prompt_frame.columnconfigure(0, weight=1)
        prompt_frame.rowconfigure(0, weight=1)
        self.prompt_text = scrolledtext.ScrolledText(prompt_frame, height=14, wrap="word", undo=True)
        self.prompt_text.grid(row=0, column=0, sticky="nsew")

        paste_head = ttk.Frame(main)
        paste_head.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self.paste_label = ttk.Label(paste_head, text="Вставка ответа модели")
        self.paste_label.pack(side="left")
        self.btn_paste_clip = ttk.Button(
            paste_head, text="Вставить из буфера", command=self._paste_clipboard_into_paste
        )
        self.btn_paste_clip.pack(side="right", padx=2)
        self.btn_clear_paste = ttk.Button(paste_head, text="Очистить", command=self._clear_paste)
        self.btn_clear_paste.pack(side="right", padx=2)

        paste_frame = ttk.Frame(main)
        paste_frame.grid(row=5, column=0, sticky="nsew")
        paste_frame.columnconfigure(0, weight=1)
        paste_frame.rowconfigure(0, weight=1)
        self.paste_text = scrolledtext.ScrolledText(paste_frame, height=10, wrap="word", undo=True)
        self.paste_text.grid(row=0, column=0, sticky="nsew")

        # macOS Tk often has empty Cmd+V bindings — wire explicitly
        self._wire_text_editing(self.prompt_text)
        self._wire_text_editing(self.paste_text)
        for child in side.winfo_children():
            if isinstance(child, ttk.Entry):
                self._wire_entry_editing(child)

        bottom = ttk.Frame(main)
        bottom.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(bottom, text="← Назад", command=self._prev).pack(side="left")
        ttk.Button(bottom, text="Далее →", command=self._next).pack(side="left", padx=6)
        ttk.Label(bottom, textvariable=self.batch_var).pack(side="left", padx=8)
        ttk.Label(bottom, textvariable=self.status_var).pack(side="left", padx=8)

    def _clear_toolbar(self) -> None:
        for w in self.toolbar.winfo_children():
            w.destroy()

    # --- clipboard / editing (macOS Tk fix) ---

    def _clipboard_text(self) -> str:
        try:
            data = self.clipboard_get()
            if data:
                return data
        except tk.TclError:
            pass
        try:
            data = self.selection_get(selection="CLIPBOARD")
            if data:
                return data
        except tk.TclError:
            pass
        # Fallback for macOS when Tk clipboard is empty but NSPasteboard has text
        try:
            import subprocess

            data = subprocess.check_output(["pbpaste"], text=True, stderr=subprocess.DEVNULL)
            if data:
                return data
        except (FileNotFoundError, subprocess.CalledProcessError, OSError):
            pass
        raise ValueError(
            "буфер обмена пуст или недоступен — скопируйте текст ещё раз "
            "и нажмите «Вставить из буфера»"
        )

    def _text_paste(self, widget: tk.Text, _event=None):
        try:
            data = self._clipboard_text()
        except ValueError:
            return "break"
        try:
            widget.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        widget.insert("insert", data)
        widget.see("insert")
        return "break"

    def _text_copy(self, widget: tk.Text, _event=None):
        try:
            data = widget.get("sel.first", "sel.last")
        except tk.TclError:
            return "break"
        self.clipboard_clear()
        self.clipboard_append(data)
        try:
            self.update()  # flush clipboard on macOS
        except tk.TclError:
            pass
        return "break"

    def _text_cut(self, widget: tk.Text, _event=None):
        self._text_copy(widget)
        try:
            widget.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        return "break"

    def _text_select_all(self, widget: tk.Text, _event=None):
        widget.tag_add("sel", "1.0", "end-1c")
        widget.mark_set("insert", "1.0")
        widget.see("insert")
        return "break"

    def _wire_text_editing(self, widget: tk.Text) -> None:
        for seq in (
            "<Command-v>",
            "<Control-v>",
            "<Command-V>",
            "<Control-V>",
            "<<Paste>>",
            "<Shift-Insert>",
        ):
            widget.bind(seq, lambda e, w=widget: self._text_paste(w, e))
        for seq in ("<Command-c>", "<Control-c>", "<Command-C>", "<Control-C>", "<<Copy>>"):
            widget.bind(seq, lambda e, w=widget: self._text_copy(w, e))
        for seq in ("<Command-x>", "<Control-x>", "<Command-X>", "<Control-X>", "<<Cut>>"):
            widget.bind(seq, lambda e, w=widget: self._text_cut(w, e))
        for seq in ("<Command-a>", "<Control-a>", "<Command-A>", "<Control-A>"):
            widget.bind(seq, lambda e, w=widget: self._text_select_all(w, e))

        menu = tk.Menu(widget, tearoff=0)
        menu.add_command(label="Вырезать", command=lambda w=widget: self._text_cut(w))
        menu.add_command(label="Копировать", command=lambda w=widget: self._text_copy(w))
        menu.add_command(label="Вставить", command=lambda w=widget: self._text_paste(w))
        menu.add_separator()
        menu.add_command(label="Выделить всё", command=lambda w=widget: self._text_select_all(w))

        def popup(event, m=menu):
            try:
                m.tk_popup(event.x_root, event.y_root)
            finally:
                m.grab_release()
            return "break"

        widget.bind("<Button-2>", popup)  # macOS often secondary click
        widget.bind("<Button-3>", popup)
        widget.bind("<Control-Button-1>", popup)

    def _wire_entry_editing(self, widget: ttk.Entry) -> None:
        def paste(_event=None):
            try:
                data = self._clipboard_text()
            except ValueError:
                return "break"
            try:
                widget.delete("sel.first", "sel.last")
            except tk.TclError:
                pass
            widget.insert("insert", data)
            return "break"

        def copy(_event=None):
            try:
                data = widget.selection_get()
            except tk.TclError:
                return "break"
            self.clipboard_clear()
            self.clipboard_append(data)
            return "break"

        def select_all(_event=None):
            widget.selection_range(0, "end")
            return "break"

        for seq in ("<Command-v>", "<Control-v>", "<<Paste>>"):
            widget.bind(seq, paste)
        for seq in ("<Command-c>", "<Control-c>", "<<Copy>>"):
            widget.bind(seq, copy)
        for seq in ("<Command-a>", "<Control-a>"):
            widget.bind(seq, select_all)

    def _paste_clipboard_into_paste(self) -> None:
        try:
            data = self._clipboard_text()
        except ValueError as e:
            self._err(e)
            return
        # replace placeholder / previous content for reliability
        self.paste_text.delete("1.0", tk.END)
        self.paste_text.insert("1.0", data)
        self.paste_text.focus_set()
        self.status_var.set(f"Вставлено из буфера: {len(data)} символов")

    def _clear_paste(self) -> None:
        self.paste_text.delete("1.0", tk.END)
        self.paste_text.focus_set()

    def _step_index_by_id(self, step_id: str) -> int:
        for i, s in enumerate(STEPS):
            if s.id == step_id:
                return i
        raise KeyError(step_id)

    def _set_paste_ui(self, *, enabled: bool, label: str) -> None:
        self.paste_label.configure(text=label)
        state = "normal" if enabled else "disabled"
        self.btn_paste_clip.configure(state=state)
        self.btn_clear_paste.configure(state=state)
        self.paste_text.configure(state="normal")
        if not enabled:
            self.paste_text.delete("1.0", tk.END)
            self.paste_text.insert(
                "1.0",
                "На этом шаге ответ модели не нужен — ИИ не вызываем.\n"
                "Смотрите подсказку сверху и кнопку «Что дальше».",
            )
            self.paste_text.configure(state="disabled")

    def _show_step(self, index: int) -> None:
        self.step_index = max(0, min(index, len(STEPS) - 1))
        step = STEPS[self.step_index]
        self.step_list.selection_clear(0, tk.END)
        self.step_list.selection_set(self.step_index)
        self.step_list.see(self.step_index)
        self.title_label.configure(text=f"Шаг {step.number}. {step.title_ru}")
        self.hint_label.configure(text=step.hint_ru)
        self._clear_toolbar()
        self.prompt_text.configure(state="normal")
        self.prompt_text.delete("1.0", tk.END)
        self.paste_text.configure(state="normal")
        self.paste_text.delete("1.0", tk.END)

        needs_ai = step.action == "prompt"
        if step.id == "report":
            self._set_paste_ui(enabled=False, label="Вставка не нужна (отчёт)")
        elif needs_ai:
            self._set_paste_ui(enabled=True, label="Сюда — ответ внешней ИИ (после копирования промпта)")
        else:
            self._set_paste_ui(enabled=False, label="ИИ на этом шаге не используется")

        if step.id == "pico":
            ttk.Button(
                self.toolbar, text="Собрать промпт PICO", command=self._build_pico
            ).pack(side="left", padx=2)
            ttk.Button(self.toolbar, text="Копировать промпт", command=self._copy_prompt).pack(
                side="left", padx=2
            )
            ttk.Button(
                self.toolbar, text="Сохранить ответ PICO", command=self._apply_pico
            ).pack(side="left", padx=2)
            short_q = self.state.get("short_question") or self.state.get("question") or ""
            if self.state.get("pico_brief"):
                self.prompt_text.insert(
                    "1.0",
                    f"Короткий вопрос:\n{short_q}\n\n"
                    "— PICO-бриф уже сохранён. Можно заново нажать «Собрать промпт PICO» "
                    "(сначала впишите короткий вопрос сюда) или перейти к Expansion.\n\n"
                    f"Сохранённый бриф (фрагмент):\n{(self.state.get('pico_brief') or '')[:1200]}",
                )
                self.paste_text.insert("1.0", self.state.get("pico_brief") or "")
            else:
                self.prompt_text.insert(
                    "1.0",
                    short_q
                    or "Введите короткий клинический вопрос здесь, затем «Собрать промпт PICO».",
                )
                self.paste_text.insert(
                    "1.0",
                    "(сюда вставьте заполненный длинный PICO-промпт от внешней модели)",
                )
        elif step.id == "expand":
            ttk.Button(self.toolbar, text="Собрать промпт", command=self._build_expand).pack(
                side="left", padx=2
            )
            ttk.Button(self.toolbar, text="Копировать промпт", command=self._copy_prompt).pack(
                side="left", padx=2
            )
            ttk.Button(self.toolbar, text="Применить JSON", command=self._apply_expand).pack(
                side="left", padx=2
            )
            if self.state.get("query"):
                self.prompt_text.insert(
                    "1.0",
                    f"Текущий query:\n{self.state.get('query')}\n\n"
                    f"Критерии:\n{self.state.get('inclusion_criteria')}\n\n"
                    "Нажмите «Собрать промпт», чтобы получить текст для модели.",
                )
            elif self.state.get("pico_brief"):
                self.prompt_text.insert(
                    "1.0",
                    "PICO-бриф есть. Нажмите «Собрать промпт» — модель вернёт JSON "
                    "query + inclusion_criteria.",
                )
        elif step.id == "pubmed":
            ttk.Button(self.toolbar, text="Запросить PubMed", command=self._run_pubmed).pack(
                side="left", padx=2
            )
            if self.state.get("titles"):
                ttk.Button(
                    self.toolbar,
                    text="Что дальше → скрининг в ИИ",
                    command=self._goto_title_screen_ready,
                ).pack(side="left", padx=2)
            n = len(self.state.get("titles") or [])
            self.prompt_text.insert(
                "1.0",
                "ЭТОТ ШАГ БЕЗ ИИ.\n"
                "Кнопка «Запросить PubMed» только скачивает заголовки с NCBI.\n"
                "Состояние: ~/.sr_exp_no_batches/sr_exp_state.json\n\n"
                f"Query:\n{self.state.get('query') or '(нет — сначала Expansion)'}\n\n"
                f"Найдено в PubMed (count): {self.state.get('pubmed_count')}\n"
                f"Загружено заголовков в программу: {n}\n\n"
                "Дальше: кнопка «Что дальше → скрининг в ИИ» "
                "(шаг 4: собрать промпт со списком titles и отправить во внешний чат).",
            )
        elif step.id == "title_screen":
            ttk.Button(
                self.toolbar,
                text="1. Собрать промпт (все titles)",
                command=lambda: self._build_title(True, True),
            ).pack(side="left", padx=2)
            ttk.Button(self.toolbar, text="2. Копировать", command=self._copy_prompt).pack(
                side="left", padx=2
            )
            ttk.Button(
                self.toolbar, text="3. Применить JSON", command=self._apply_title
            ).pack(side="left", padx=2)
            prog = engine.title_screen_progress(self.state)
            self.prompt_text.insert(
                "1.0",
                "TITLE SCREEN — режим no_batches (ОДИН промпт на все заголовки).\n"
                f"Готово решений: {prog.get('decided')}/{prog.get('total_items')}.\n\n"
                "1) Собрать промпт → ⌘V во внешний чат\n"
                "2) JSON INCLUDE/EXCLUDE по ВСЕМ PMID → «Вставить из буфера»\n"
                "3) «Применить JSON».",
            )
            self.batch_var.set("no_batches · titles")
        elif step.id == "abstract_fetch":
            ttk.Button(self.toolbar, text="Скачать абстракты", command=self._run_abstracts).pack(
                side="left", padx=2
            )
            if self.state.get("abstract_map"):
                ttk.Button(
                    self.toolbar,
                    text="Что дальше → скрининг abstracts в ИИ",
                    command=self._goto_abstract_screen_ready,
                ).pack(side="left", padx=2)
            self.prompt_text.insert(
                "1.0",
                "ЭТОТ ШАГ БЕЗ ИИ — только скачивание abstracts с NCBI.\n\n"
                f"Title INCLUDE: {len(engine.title_include_pmids(self.state))}\n"
                f"Абстрактов в состоянии: {len(self.state.get('abstract_map') or {})}\n\n"
                "После загрузки → «Что дальше → скрининг abstracts в ИИ» (шаг 6).",
            )
        elif step.id == "abstract_screen":
            ttk.Button(
                self.toolbar,
                text="1. Собрать промпт (все abstracts)",
                command=lambda: self._build_abs_screen(True, True),
            ).pack(side="left", padx=2)
            ttk.Button(self.toolbar, text="2. Копировать", command=self._copy_prompt).pack(
                side="left", padx=2
            )
            ttk.Button(
                self.toolbar, text="3. Применить JSON", command=self._apply_abs_screen
            ).pack(side="left", padx=2)
            prog = engine.abstract_screen_progress(self.state)
            self.prompt_text.insert(
                "1.0",
                "ABSTRACT SCREEN — no_batches: один промпт на все abstracts.\n"
                f"Готово: {prog.get('decided')}/{prog.get('total_items')}.\n\n"
                "Собрать → чат → JSON → применить.",
            )
            self.batch_var.set("no_batches · abstracts")
        elif step.id == "extract":
            ttk.Button(
                self.toolbar,
                text="1. Собрать промпт (все extracts)",
                command=lambda: self._build_extract(True, True),
            ).pack(side="left", padx=2)
            ttk.Button(self.toolbar, text="2. Копировать", command=self._copy_prompt).pack(
                side="left", padx=2
            )
            ttk.Button(
                self.toolbar, text="3. Применить JSON", command=self._apply_extract
            ).pack(side="left", padx=2)
            prog = engine.extract_progress(self.state)
            self.prompt_text.insert(
                "1.0",
                "EXTRACT — no_batches: один промпт на все INCLUDE.\n"
                f"Готово: {prog.get('decided')}/{prog.get('total_items')}.\n\n"
                "Собрать → чат → JSON экстрактов → применить.",
            )
            self.batch_var.set("no_batches · extract")
        elif step.id == "synthesis":
            ttk.Button(
                self.toolbar, text="1. Собрать промпт", command=self._build_synth
            ).pack(side="left", padx=2)
            ttk.Button(
                self.toolbar, text="2. Копировать промпт", command=self._copy_prompt
            ).pack(side="left", padx=2)
            ttk.Button(
                self.toolbar, text="3. Применить JSON", command=self._apply_synth
            ).pack(side="left", padx=2)
            n_ext = len(self.state.get("extracts") or [])
            syn = self.state.get("synthesis") or {}
            syn_title = (syn.get("title") or "").strip() if isinstance(syn, dict) else ""
            if n_ext == 0:
                howto = (
                    "ШАГ 8 — СИНТЕЗ (нужна внешняя ИИ)\n\n"
                    "Сейчас экстрактов: 0. Промпт собрать нельзя.\n"
                    "→ Вернитесь к шагу 7 (Extract) или «Загрузить состояние…».\n\n"
                    "Когда экстракты будут:\n"
                    "1) «1. Собрать промпт» — ВЕРХНЕЕ окно заполнится текстом для чата\n"
                    "   (клинический вопрос + JSON экстрактов + шаблон ответа).\n"
                    "2) «2. Копировать промпт» → ⌘V во внешний чат (ChatGPT / DeepSeek / …).\n"
                    "3) Модель вернёт один JSON (summary, themes, PRISMA, PMID…).\n"
                    "4) «Вставить из буфера» в НИЖНЕЕ окно → «3. Применить JSON».\n"
                    "Батчей на этом шаге нет — один большой промпт на весь синтез."
                )
            elif syn_title:
                howto = (
                    f"Синтез уже сохранён: «{syn_title}».\n"
                    f"Экстрактов в state: {n_ext}.\n\n"
                    "Можно заново: «1. Собрать промпт» → чат → вставить JSON вниз → «3. Применить».\n"
                    "Или «Далее» → шаг 9 (отчёт и аудит)."
                )
            else:
                howto = (
                    f"ШАГ 8 — СИНТЕЗ. Экстрактов готово: {n_ext}.\n\n"
                    "ВЕРХНЕЕ окно = промпт ДЛЯ внешней ИИ (ещё не собран).\n"
                    "НИЖНЕЕ окно = сюда JSON-ОТВЕТ модели.\n\n"
                    "Порядок:\n"
                    "1) Нажмите «1. Собрать промпт» — сюда попадут вопрос, counts и все экстракты.\n"
                    "2) «2. Копировать промпт» → вставьте во внешний чат (⌘V).\n"
                    "3) Скопируйте JSON-ответ модели → «Вставить из буфера» ниже.\n"
                    "4) «3. Применить JSON» — синтез сохранится в state.\n\n"
                    "Ожидаемые поля ответа: title, executive_summary, methods_narrative,\n"
                    "results_by_theme, prisma_flow, included_pmids…\n"
                    "Батчей нет: один промпт на все экстракты."
                )
            self.prompt_text.insert("1.0", howto)
            self._set_paste_ui(
                enabled=True,
                label="Сюда — JSON-ответ синтеза от внешней ИИ (не промпт)",
            )
            if not syn_title:
                self.paste_text.insert(
                    "1.0",
                    "(после ответа модели: «Вставить из буфера», затем «3. Применить JSON»)",
                )
        elif step.id == "report":
            ttk.Button(self.toolbar, text="Проверка отчёта", command=self._run_audit).pack(
                side="left", padx=2
            )
            ttk.Button(
                self.toolbar, text="Сохранить HTML+DOCX", command=self._write_reports
            ).pack(side="left", padx=2)
            ttk.Button(
                self.toolbar, text="Другая папка…", command=self._write_reports_other
            ).pack(side="left", padx=2)
            default_dir = report.default_report_dir()
            self.prompt_text.insert(
                "1.0",
                "1) «Проверка отчёта» — автоаудит без записи файлов.\n"
                f"2) «Сохранить HTML+DOCX» → по умолчанию:\n   {default_dir}\n"
                "   Форматы только .html и .docx (папка создаётся при необходимости).\n"
                "3) «Другая папка…» — выбрать каталог вручную.\n"
                "После сохранения вручную сверьте 2–3 тезиса summary с abstracts.",
            )

    # --- navigation ---

    def _on_list_select(self, _event=None) -> None:
        sel = self.step_list.curselection()
        if sel:
            self._show_step(int(sel[0]))

    def _prev(self) -> None:
        self._show_step(self.step_index - 1)

    def _next(self) -> None:
        self._show_step(self.step_index + 1)

    # --- helpers ---

    def _paste(self) -> str:
        return self.paste_text.get("1.0", tk.END)

    def _set_prompt(self, text: str) -> None:
        self.prompt_text.delete("1.0", tk.END)
        self.prompt_text.insert("1.0", text)

    def _copy_prompt(self) -> None:
        text = self.prompt_text.get("1.0", tk.END)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status_var.set("Промпт скопирован в буфер обмена")

    def _persist_settings(self) -> None:
        self.state["ncbi_email"] = self.email_var.get().strip() or "sr-exp@localhost"
        try:
            self.state["title_max"] = int(self.title_max_var.get().strip() or "300")
        except ValueError:
            self.state["title_max"] = 300
            self.title_max_var.set("300")
        # no_batches: всегда один промпт на весь список
        self.state["title_batch"] = 10**9
        self.state["abstract_batch"] = 10**9
        self.state["extract_batch"] = 10**9

    def _refresh_batch_label(self, kind: str) -> None:
        if kind == "title":
            prog = engine.title_screen_progress(self.state)
        elif kind == "abstract":
            prog = engine.abstract_screen_progress(self.state)
        else:
            prog = engine.extract_progress(self.state)
        mark = "готово" if prog.get("complete") else "в работе"
        self.batch_var.set(
            f"no_batches · {prog.get('decided', 0)}/{prog.get('total_items', 0)} · {mark}"
        )


    def _nudge_batch(self, kind: str, delta: int) -> None:
        self._persist_settings()
        if kind == "title":
            batches = engine.title_batches(self.state)
            key = "title_batch_index"
        elif kind == "abstract":
            batches = engine.abstract_batches(self.state)
            key = "abstract_batch_index"
        else:
            batches = engine.extract_batches(self.state)
            key = "extract_batch_index"
        if not batches:
            return
        cur = int(self.state.get(key) or 0) + delta
        self.state[key] = max(0, min(cur, len(batches) - 1))
        self._show_step(self.step_index)

    def _save(self) -> None:
        self._persist_settings()
        engine.save_state(self.state_path, self.state)
        self.status_var.set(f"Сохранено: {self.state_path}")
        self._refresh_status()

    def _load_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Загрузить JSON состояния",
            filetypes=[("JSON", "*.json"), ("All", "*.*")],
        )
        if not path:
            return
        self.state_path = Path(path)
        self.state = engine.load_state(self.state_path)
        self.email_var.set(self.state.get("ncbi_email") or "sr-exp@localhost")
        self.title_max_var.set(str(self.state.get("title_max") or 300))
        self.title_batch_var.set(str(self.state.get("title_batch") or engine.DEFAULT_TITLE_BATCH))
        self.abstract_batch_var.set(
            str(self.state.get("abstract_batch") or engine.DEFAULT_ABSTRACT_BATCH)
        )
        self.extract_batch_var.set(
            str(self.state.get("extract_batch") or engine.DEFAULT_EXTRACT_BATCH)
        )
        self._show_step(self.step_index)
        self._refresh_status()
        self.status_var.set(f"Загружено: {self.state_path}")

    def _reset(self) -> None:
        if not messagebox.askyesno("Сброс", "Очистить текущее состояние в памяти?"):
            return
        keep_email = self.email_var.get()
        self.state = {"ncbi_email": keep_email}
        self._show_step(0)
        self._refresh_status()
        self.status_var.set("Состояние очищено (файл на диске не тронут, пока не сохраните)")

    def _refresh_status(self) -> None:
        st = engine.pipeline_status(self.state)
        self.status_var.set(
            f"titles {st['n_titles']} | title+ {st['n_title_include']} | "
            f"abs {st['n_abstracts']} | abs+ {st['n_abstract_include']} | "
            f"ext {st['n_extracts']} | synth {'yes' if st['has_synthesis'] else 'no'}"
        )

    def _busy(self, msg: str) -> None:
        self.status_var.set(msg)
        self.update_idletasks()

    def _err(self, e: Exception) -> None:
        messagebox.showerror("Ошибка", str(e))
        self.status_var.set(f"Ошибка: {e}")

    # --- step actions ---

    def _current_short_question(self) -> str:
        """Короткий вопрос: из state или из верхнего поля (если там ещё не мета-промпт)."""
        text = self.prompt_text.get("1.0", tk.END).strip()
        if text.startswith("Ты методолог systematic review"):
            return (self.state.get("short_question") or self.state.get("question") or "").strip()
        if text.startswith("Короткий вопрос:"):
            return (self.state.get("short_question") or self.state.get("question") or "").strip()
        if text and "Собрать промпт PICO" not in text:
            # user may have typed/edited short question in the upper box
            if not text.startswith("Введите короткий"):
                return text
        return (self.state.get("short_question") or self.state.get("question") or "").strip()

    def _build_pico(self) -> None:
        q = self._current_short_question()
        if not q or q.startswith("Введите короткий"):
            # try raw upper field once more
            q = self.prompt_text.get("1.0", tk.END).strip()
        if not q or q.startswith("Введите короткий") or q.startswith("Ты методолог"):
            self._err(ValueError("введите короткий клинический вопрос в верхнее поле"))
            return
        self.state["short_question"] = q
        self.state["question"] = q
        self._set_prompt(engine.pico_meta_prompt(q))
        self.status_var.set("Мета-промпт PICO собран — скопируйте во внешний чат")

    def _apply_pico(self) -> None:
        try:
            q = (self.state.get("short_question") or self.state.get("question") or "").strip()
            if not q:
                q = self._current_short_question()
            engine.apply_pico(self.state, q, self._paste())
            self._save()
            messagebox.showinfo(
                "OK",
                "PICO-промпт сохранён. Дальше — шаг Expansion (MeSH/query JSON).",
            )
            self._show_step(self.step_index)
        except Exception as e:
            self._err(e)

    def _build_expand(self) -> None:
        q = (self.state.get("question") or self.state.get("short_question") or "").strip()
        brief = (self.state.get("pico_brief") or "").strip()
        if not q and not brief:
            self._err(ValueError("сначала шаг 1: короткий вопрос и PICO-ответ"))
            return
        try:
            self._set_prompt(engine.expand_prompt(q, pico_brief=brief))
        except Exception as e:
            self._err(e)

    def _apply_expand(self) -> None:
        try:
            engine.apply_expand(self.state, self._paste())
            self._save()
            messagebox.showinfo("OK", "Query и критерии применены.")
            self._show_step(self.step_index)
        except Exception as e:
            self._err(e)

    def _goto_title_screen_ready(self) -> None:
        """Шаг 4 + сразу собрать промпт и скопировать в буфер."""
        idx = self._step_index_by_id("title_screen")
        self._show_step(idx)
        try:
            self._build_title(copy_after=True, announce=True)
        except Exception as e:
            self._err(e)

    def _goto_abstract_screen_ready(self) -> None:
        idx = self._step_index_by_id("abstract_screen")
        self._show_step(idx)
        try:
            self._build_abs_screen(copy_after=True, announce=True)
        except Exception as e:
            self._err(e)

    def _run_pubmed(self) -> None:
        self._persist_settings()

        def work() -> None:
            try:
                self.after(0, lambda: self._busy("Запрос к PubMed…"))
                engine.pubmed_fetch(
                    self.state,
                    title_max=int(self.state.get("title_max") or 300),
                    email=self.email_var.get().strip() or "sr-exp@localhost",
                )
                self.after(0, self._save)

                def done() -> None:
                    n = len(self.state.get("titles") or [])
                    go = messagebox.askyesno(
                        "PubMed готов — ИИ ещё не нужен был",
                        f"Найдено в PubMed: {self.state.get('pubmed_count')}\n"
                        f"Загружено заголовков: {n}\n"
                        "Режим no_batches: один большой промпт на все titles.\n"
                        f"Файл состояния: {self.state_path}\n\n"
                        "Перейти к шагу 4 и скопировать промпт в буфер?",
                    )
                    if go:
                        self._goto_title_screen_ready()
                    else:
                        self._show_step(self.step_index)

                self.after(0, done)
            except Exception as e:
                self.after(0, lambda: self._err(e))

        threading.Thread(target=work, daemon=True).start()

    def _build_title(self, copy_after: bool = False, announce: bool = False) -> None:
        try:
            self._persist_settings()
            if not (self.state.get("titles") or []):
                raise ValueError("нет заголовков — сначала PubMed")
            text = engine.title_screen_prompt(self.state)
            self._set_prompt(text)
            prog = engine.title_screen_progress(self.state)
            if copy_after:
                self.clipboard_clear()
                self.clipboard_append(text)
                try:
                    self.update()
                except tk.TclError:
                    pass
            if announce or copy_after:
                messagebox.showinfo(
                    "Промпт для ИИ готов",
                    f"Все {prog.get('total_items')} titles в одном промпте — скопированы в буфер.\n\n"
                    "1) ⌘V во внешний чат\n"
                    "2) JSON INCLUDE/EXCLUDE по ВСЕМ PMID\n"
                    "3) «Вставить из буфера» → «Применить JSON»",
                )
                self.status_var.set(f"Title-промпт ({prog.get('total_items')} шт.) скопирован")
            else:
                self.status_var.set("Промпт собран — нажмите «Копировать»")
            self.batch_var.set("no_batches · titles")
        except Exception as e:
            self._err(e)

    def _apply_title(self) -> None:
        try:
            self._persist_settings()
            engine.apply_title_screen(self.state, self._paste())
            self._save()
            prog = engine.title_screen_progress(self.state)
            n = len(engine.title_include_pmids(self.state))
            self.paste_text.delete("1.0", tk.END)
            if prog.get("complete"):
                go = messagebox.askyesno(
                    "Title screen готов",
                    f"Решений: {prog.get('decided')}/{prog.get('total_items')}\n"
                    f"INCLUDE: {n}\n\n"
                    "Дальше шаг 5 — скачать abstracts (без ИИ).\n"
                    "Перейти?",
                )
                self._refresh_status()
                self.batch_var.set("no_batches · titles")
                if go:
                    self._show_step(self._step_index_by_id("abstract_fetch"))
            else:
                messagebox.showwarning(
                    "Ответ неполный",
                    f"Пока {prog.get('decided')}/{prog.get('total_items')}.\n"
                    "В режиме no_batches нужны решения по ВСЕМ PMID за один ответ.",
                )
                self._refresh_status()
        except Exception as e:
            self._err(e)

    def _run_abstracts(self) -> None:
        def work() -> None:
            try:
                self.after(0, lambda: self._busy("Загрузка абстрактов…"))
                engine.abstract_fetch(
                    self.state, email=self.email_var.get().strip() or "sr-exp@localhost"
                )
                self.after(0, self._save)

                def done() -> None:
                    n = len(self.state.get("abstract_map") or {})
                    go = messagebox.askyesno(
                        "Abstracts загружены — снова без ИИ",
                        f"Скачано abstracts: {n}\n"
                        "Режим no_batches: один промпт на все abstracts.\n\n"
                        "Перейти к шагу 6 и скопировать промпт?",
                    )
                    if go:
                        self._goto_abstract_screen_ready()
                    else:
                        self._show_step(self.step_index)

                self.after(0, done)
            except Exception as e:
                self.after(0, lambda: self._err(e))

        threading.Thread(target=work, daemon=True).start()

    def _build_abs_screen(self, copy_after: bool = False, announce: bool = False) -> None:
        try:
            self._persist_settings()
            if not (self.state.get("abstract_map") or {}):
                raise ValueError("нет абстрактов — сначала Abstract fetch")
            text = engine.abstract_screen_prompt(self.state)
            self._set_prompt(text)
            prog = engine.abstract_screen_progress(self.state)
            if copy_after:
                self.clipboard_clear()
                self.clipboard_append(text)
                try:
                    self.update()
                except tk.TclError:
                    pass
            if announce or copy_after:
                messagebox.showinfo(
                    "Промпт abstracts для ИИ",
                    f"Все {prog.get('total_items')} abstracts в одном промпте (буфер).\n\n"
                    "Чат → JSON → «Вставить из буфера» → «Применить JSON».",
                )
                self.status_var.set(f"Abstract-промпт ({prog.get('total_items')}) скопирован")
            else:
                self.status_var.set("Промпт собран — нажмите «Копировать»")
            self.batch_var.set("no_batches · abstracts")
        except Exception as e:
            self._err(e)

    def _apply_abs_screen(self) -> None:
        try:
            self._persist_settings()
            engine.apply_abstract_screen(self.state, self._paste())
            self._save()
            prog = engine.abstract_screen_progress(self.state)
            n = len(engine.abstract_include_pmids(self.state))
            self.paste_text.delete("1.0", tk.END)
            if prog.get("complete"):
                messagebox.showinfo(
                    "Abstract screen готов",
                    f"INCLUDE: {n}\n\nДальше шаг 7 Extract (тоже одним промптом).",
                )
                self._refresh_status()
                self.batch_var.set("no_batches · abstracts")
            else:
                messagebox.showwarning(
                    "Ответ неполный",
                    f"{prog.get('decided')}/{prog.get('total_items')} — нужны все PMID.",
                )
                self._refresh_status()
        except Exception as e:
            self._err(e)

    def _build_extract(self, copy_after: bool = False, announce: bool = False) -> None:
        try:
            self._persist_settings()
            if not engine.abstract_include_pmids(self.state):
                raise ValueError("нет INCLUDE по абстрактам")
            text = engine.extract_prompt(self.state)
            self._set_prompt(text)
            prog = engine.extract_progress(self.state)
            if copy_after:
                self.clipboard_clear()
                self.clipboard_append(text)
                try:
                    self.update()
                except tk.TclError:
                    pass
            if announce or copy_after:
                messagebox.showinfo(
                    "Extract-промпт для ИИ",
                    f"Все {prog.get('total_items')} PMIDs в одном промпте (буфер).",
                )
            self.batch_var.set("no_batches · extract")
        except Exception as e:
            self._err(e)

    def _apply_extract(self) -> None:
        try:
            self._persist_settings()
            engine.apply_extract(self.state, self._paste())
            self._save()
            prog = engine.extract_progress(self.state)
            self.paste_text.delete("1.0", tk.END)
            if prog.get("complete"):
                messagebox.showinfo(
                    "Extract готов",
                    f"Экстрактов: {prog.get('decided')}/{prog.get('total_items')}\n"
                    "Дальше шаг 8 Synthesis.",
                )
                self._refresh_status()
                self.batch_var.set("no_batches · extract")
            else:
                messagebox.showwarning(
                    "Ответ неполный",
                    f"{prog.get('decided')}/{prog.get('total_items')} — нужны все INCLUDE.",
                )
                self._refresh_status()
        except Exception as e:
            self._err(e)

    def _build_synth(self) -> None:
        try:
            if not (self.state.get("extracts") or []):
                raise ValueError(
                    "нет экстрактов — сначала шаг 7 (Extract) или «Загрузить состояние…»"
                )
            prompt = engine.synthesis_prompt(self.state)
            self._set_prompt(prompt)
            self._copy_prompt()
            messagebox.showinfo(
                "Промпт синтеза готов",
                f"В буфере промпт по {len(self.state.get('extracts') or [])} экстрактам.\n\n"
                "1) ⌘V во внешний чат.\n"
                "2) Скопируйте JSON-ответ модели.\n"
                "3) Здесь: «Вставить из буфера» в нижнее окно → «3. Применить JSON».",
            )
        except Exception as e:
            self._err(e)

    def _apply_synth(self) -> None:
        try:
            raw = self._paste().strip()
            if not raw or raw.startswith("(после ответа"):
                raise ValueError(
                    "нижнее окно пустое — вставьте JSON-ответ модели "
                    "(«Вставить из буфера»), не промпт"
                )
            engine.apply_synthesis(self.state, raw)
            self._save()
            messagebox.showinfo(
                "Синтез сохранён",
                "Можно «Далее» → шаг 9 (Проверка отчёта → HTML+DOCX).",
            )
            self._refresh_status()
            self._show_step(self.step_index)
        except Exception as e:
            self._err(e)

    def _run_audit(self) -> None:
        try:
            ar = audit.run_audit(self.state)
            self.state["audit"] = ar
            text = audit.format_audit_text(ar)
            self._set_prompt(text)
            self._save()
            if ar.get("ok"):
                messagebox.showinfo("Аудит OK", text[:1500])
            else:
                messagebox.showwarning("Аудит: есть ошибки", text[:1500])
            self._refresh_status()
        except Exception as e:
            self._err(e)

    def _write_reports(self) -> None:
        self._save_reports_to(report.default_report_dir())

    def _write_reports_other(self) -> None:
        initial = report.default_report_dir()
        initial.mkdir(parents=True, exist_ok=True)
        out = filedialog.askdirectory(
            title="Папка для отчётов (HTML + DOCX)",
            initialdir=str(initial),
        )
        if not out:
            return
        self._save_reports_to(Path(out))

    def _save_reports_to(self, out: Path) -> None:
        if not (self.state.get("synthesis") or self.state.get("extracts")):
            if not messagebox.askyesno(
                "Мало данных",
                "Синтеза ещё нет. Всё равно сохранить текущее состояние как отчёт?",
            ):
                return
        try:
            ar = audit.run_audit(self.state)
            self.state["audit"] = ar
            paths = report.write_reports(self.state, out)
            self._save()
            summary = audit.format_audit_text(ar)
            self._set_prompt(summary)
            msg = (
                f"Папка: {paths.get('dir')}\n"
                f"HTML: {paths.get('html')}\n"
                f"DOCX: {paths.get('docx')}\n\n"
                + summary[:1200]
            )
            if ar.get("ok"):
                messagebox.showinfo("Готово", msg)
            else:
                messagebox.showwarning("Отчёт сохранён, но аудит с ошибками", msg)
        except Exception as e:
            self._err(e)


def main() -> None:
    app = SrExpApp()
    app.mainloop()


if __name__ == "__main__":
    main()
