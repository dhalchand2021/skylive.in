"""Tk layout and views for the Windows companion. No worker or audio I/O."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from collections import deque
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

from .config import Config, split_spec

MODES = {"Plan only": "dry-run", "In the app": "background", "Control computer": "drive", "Guide me": "guide"}
CAPTURES = {"Screen": "screen", "Private (selected app)": "app"}


class DesktopLayout:
    @staticmethod
    def _label(options: dict[str, str], value: str) -> str:
        return next(label for label, code in options.items() if code == value)

    def _build_ui(self) -> None:
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self._ui_bg, self._sidebar_bg = "#f5f6f8", "#eceef2"
        self._surface, self._border, self._ink, self._muted = "#ffffff", "#dfe3e8", "#202733", "#657080"
        self.root.configure(background=self._ui_bg)
        style.configure("TFrame", background=self._ui_bg)
        style.configure("App.TFrame", background=self._ui_bg)
        style.configure("Sidebar.TFrame", background=self._sidebar_bg)
        style.configure("Surface.TFrame", background=self._surface, relief="solid", borderwidth=1)
        style.configure("TLabel", font=("Segoe UI", 10), foreground=self._ink, background=self._ui_bg)
        style.configure("Sidebar.TLabel", font=("Segoe UI", 10), foreground=self._ink, background=self._sidebar_bg)
        style.configure("SidebarHint.TLabel", foreground=self._muted, background=self._sidebar_bg, font=("Segoe UI", 9))
        style.configure("TButton", font=("Segoe UI", 10), padding=(10, 6))
        style.configure("Title.TLabel", font=("Segoe UI", 18, "bold"), foreground=self._ink, background=self._ui_bg)
        style.configure("Brand.TLabel", font=("Segoe UI", 19, "bold"), foreground="#24364b", background=self._sidebar_bg)
        style.configure("Section.TLabel", font=("Segoe UI", 11, "bold"), foreground=self._ink, background=self._ui_bg)
        style.configure("Hint.TLabel", foreground=self._muted, background=self._ui_bg, font=("Segoe UI", 9))
        tk_scale = float(self.root.tk.call("tk", "scaling"))
        style.configure("Treeview", font=("Segoe UI", 10), rowheight=max(32, round(24 * tk_scale)), borderwidth=0)
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("TNotebook", background=self._ui_bg, borderwidth=0)
        style.configure("TNotebook.Tab", font=("Segoe UI", 9), padding=(12, 7))
        style.configure("Sidebar.TNotebook", background=self._sidebar_bg, borderwidth=0)
        style.configure("Sidebar.TNotebook.Tab", font=("Segoe UI", 9), padding=(8, 5))
        style.configure("Card.TFrame", background=self._surface, relief="solid", borderwidth=1)
        style.configure("Surface.TLabel", font=("Segoe UI", 11, "bold"), foreground=self._ink, background=self._surface)
        style.configure("SurfaceHint.TLabel", font=("Segoe UI", 9), foreground=self._muted, background=self._surface)
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"), padding=(14, 8), foreground="#ffffff", background="#263c55")
        style.map("Accent.TButton", background=[("disabled", "#c3c9d1"), ("active", "#365574")])
        style.configure("Destructive.TButton", font=("Segoe UI", 10), foreground="#b42318", padding=(12, 7))
        shell = ttk.Frame(self.root, style="App.TFrame")
        shell.pack(fill="both", expand=True)
        self.sidebar = ttk.Frame(shell, style="Sidebar.TFrame", padding=(14, 16))
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.configure(width=255)
        self.sidebar.pack_propagate(False)
        self.content = ttk.Frame(shell, style="App.TFrame", padding=(18, 14, 18, 12))
        self.content.pack(side="left", fill="both", expand=True)
        self._build_sidebar()

        header = ttk.Frame(self.content, style="App.TFrame")
        header.pack(fill="x", pady=(0, 10))
        ttk.Label(header, text="Freefall", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="Agent workspace", style="Hint.TLabel").pack(side="left", padx=12)
        ttk.Button(header, text="Quit", command=self._close).pack(side="right")
        ttk.Label(header, textvariable=self.session_clock, style="Hint.TLabel").pack(side="right", padx=12)
        self.status_label = ttk.Label(self.content, textvariable=self.status, wraplength=700, style="Hint.TLabel")
        self.status_label.pack(fill="x", side="bottom", pady=(6, 0))
        self.content.bind("<Configure>", lambda event: self.status_label.configure(wraplength=max(220, event.width - 36)))
        notebook = ttk.Notebook(self.content)
        self.main_notebook = notebook
        notebook.pack(fill="both", expand=True)
        workspace, settings_page = ttk.Frame(notebook, padding=(2, 8, 2, 2)), ttk.Frame(notebook)
        self.workspace_tab, self.settings_tab = workspace, settings_page
        notebook.add(workspace, text="Workspace")
        notebook.add(settings_page, text="Models & settings")
        self._build_workspace(workspace)
        self._build_settings_page(settings_page, style)
        self.quick_profile.bind("<<ComboboxSelected>>", self._quick_profile_selected)
        self._refresh_profile_views()

    def _build_sidebar(self) -> None:
        ttk.Label(self.sidebar, text="Freefall", style="Brand.TLabel").pack(anchor="w")
        self.new_task_button = ttk.Button(self.sidebar, text="＋  New task", style="Accent.TButton", command=self._new_task)
        self.new_task_button.pack(fill="x", pady=(8, 11))
        ttk.Label(self.sidebar, text="MODEL", style="SidebarHint.TLabel").pack(anchor="w", pady=(2, 5))
        self.quick_profile = ttk.Combobox(self.sidebar, state="readonly", width=26)
        self.quick_profile.pack(fill="x")
        ttk.Button(self.sidebar, text="Manage models", command=self._show_settings).pack(fill="x", pady=(6, 10))
        ttk.Label(self.sidebar, text="Tasks", style="Sidebar.TLabel", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 4))
        task_actions = ttk.Frame(self.sidebar, style="Sidebar.TFrame")
        task_actions.pack(side="bottom", fill="x", pady=(7, 0))
        self.activate_button = ttk.Button(task_actions, text="Resume", command=lambda: self._task_action("activate"), state="disabled")
        self.finish_button = ttk.Button(task_actions, text="Finish", command=lambda: self._task_action("finish"), state="disabled")
        self.dismiss_button = ttk.Button(task_actions, text="Dismiss", command=lambda: self._task_action("dismiss"), state="disabled")
        for column, button in enumerate((self.activate_button, self.finish_button, self.dismiss_button)):
            task_actions.columnconfigure(column, weight=1, uniform="actions")
            button.configure(width=6, padding=(3, 6))
            button.grid(row=0, column=column, sticky="ew", padx=(0, 3))
        self.task_tabs = ttk.Notebook(self.sidebar, style="Sidebar.TNotebook")
        self.task_tabs.pack(fill="both", expand=True)
        self.active_tree = self._task_tree(self.task_tabs, "Active")
        self.history_tree = self._task_tree(self.task_tabs, "History")

    def _build_settings_page(self, page: ttk.Frame, style: ttk.Style) -> None:
        page.rowconfigure(0, weight=1)
        page.columnconfigure(0, weight=1)
        background = style.lookup("TFrame", "background") or self.root.cget("background")
        canvas = tk.Canvas(page, borderwidth=0, highlightthickness=0, background=background)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(page, orient="horizontal", command=canvas.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        canvas.configure(yscrollcommand=scrollbar.set, xscrollcommand=horizontal.set)
        content = ttk.Frame(canvas, padding=20)
        window = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: self._settings_canvas_resized(event, window))
        self.settings_canvas = canvas
        self.settings_content = content
        self.settings_scrollbar = scrollbar
        self.settings_horizontal_scrollbar = horizontal
        self._build_settings(content)
        for widget in (page, canvas, scrollbar):
            widget.bind("<MouseWheel>", self._settings_mousewheel, add="+")
        self._bind_settings_mousewheel(content)

    def _settings_canvas_resized(self, event, window: int) -> None:
        self.settings_canvas.itemconfigure(window, width=max(event.width, self.settings_content.winfo_reqwidth()))
        wraplength = max(280, event.width - 48)
        self.profile_intro_label.configure(wraplength=wraplength)
        self.profile_status_label.configure(wraplength=wraplength)

    def _bind_settings_mousewheel(self, widget: tk.Widget) -> None:
        widget.bind("<MouseWheel>", self._settings_mousewheel, add="+")
        for child in widget.winfo_children():
            self._bind_settings_mousewheel(child)

    def _settings_mousewheel(self, event) -> str | None:
        page_path = str(self.settings_tab)
        widget_path = str(event.widget)
        if widget_path != page_path and not widget_path.startswith(page_path + "."):
            return None
        self.settings_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def _build_workspace(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1, minsize=84)
        choices = ttk.Frame(parent)
        choices.grid(row=0, column=0, sticky="ew")
        choices.columnconfigure(0, weight=1, uniform="context")
        choices.columnconfigure(1, weight=1, uniform="context")
        ttk.Label(choices, text="Mode", style="Hint.TLabel").grid(row=0, column=0, sticky="w")
        self.mode_choice = ttk.Combobox(choices, textvariable=self.mode_label, values=tuple(MODES), state="readonly", width=12)
        self.mode_choice.grid(row=1, column=0, sticky="ew", padx=(0, 12))
        self.mode_choice.bind("<<ComboboxSelected>>", self._mode_selected)
        ttk.Label(choices, text="Share", style="Hint.TLabel").grid(row=0, column=1, sticky="w")
        self.capture_choice = ttk.Combobox(choices, textvariable=self.capture_label, values=tuple(CAPTURES), state="readonly", width=12)
        self.capture_choice.grid(row=1, column=1, sticky="ew")
        self.capture_choice.bind("<<ComboboxSelected>>", self._capture_selected)
        self._session_widgets.append((self.capture_choice, "readonly"))
        mode_hint = ttk.Label(choices, textvariable=self.mode_hint, style="Hint.TLabel", wraplength=240)
        mode_hint.grid(row=2, column=0, sticky="w", pady=(4, 8), padx=(0, 12))
        capture_hint = ttk.Label(choices, textvariable=self.capture_hint, style="Hint.TLabel", wraplength=240)
        capture_hint.grid(row=2, column=1, sticky="w", pady=(4, 8))
        def resize_hints(event):
            for label in (mode_hint, capture_hint):
                label.configure(wraplength=max(120, (event.width - 24) // 2))
        choices.bind("<Configure>", resize_hints)
        target_row = ttk.Frame(parent)
        target_row.grid(row=1, column=0, sticky="ew", pady=(0, 3))
        ttk.Label(target_row, text="App").pack(side="left", padx=(0, 10))
        self.target_choice = ttk.Combobox(target_row, textvariable=self.target, width=12)
        self.target_choice.pack(side="left", fill="x", expand=True)
        self.refresh_button = ttk.Button(target_row, text="Refresh", command=self.refresh_targets)
        self.refresh_button.pack(side="left", padx=(6, 18))
        ttk.Label(target_row, text="Display").pack(side="left")
        self.display_choice = ttk.Combobox(target_row, textvariable=self.display, width=5, state="readonly", values=("1",))
        self.display_choice.pack(side="left", padx=(8, 0))
        self._session_widgets.extend(((self.target_choice, "normal"), (self.refresh_button, "normal"), (self.display_choice, "readonly")))
        conversation_panel = ttk.Frame(parent, style="Surface.TFrame", padding=(14, 12))
        conversation_panel.grid(row=2, column=0, sticky="nsew", pady=(2, 8))
        self.conversation = self._text_view(conversation_panel, "Segoe UI", 11)
        self._append_text(self.conversation, "Tell Freefall what you want to do. It will show the plan and status here.\n")
        detail = ttk.Notebook(parent, height=88)
        detail.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.detail = detail
        steps_frame, activity_frame = ttk.Frame(detail, padding=8), ttk.Frame(detail, padding=8)
        detail.add(steps_frame, text="Steps")
        detail.add(activity_frame, text="Activity")
        ttk.Label(steps_frame, textvariable=self.task_title, style="Section.TLabel", wraplength=600).pack(anchor="w", pady=(0, 5))
        self.steps = self._text_view(steps_frame, "Segoe UI", 9)
        self.log = self._text_view(activity_frame, "Consolas", 9)
        parent.bind("<Configure>", lambda event: detail.configure(height=50 if event.height < 520 else 88), add="+")

        composer = ttk.Frame(parent, style="Surface.TFrame", padding=(12, 5, 12, 3))
        composer.grid(row=4, column=0, sticky="ew")
        self.composer = composer
        self.task = tk.Text(composer, height=2, wrap="word", font=("Segoe UI", 11), undo=True,
                            relief="solid", borderwidth=1, padx=12, pady=6)
        self.task.pack(fill="x", pady=(0, 4))
        controls = ttk.Frame(composer, style="Surface.TFrame")
        controls.pack(fill="x")
        self.start_button = ttk.Button(controls, text="Send task", command=self._start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(controls, text="Pause", command=self._stop, state="disabled")
        self.stop_button.pack(side="left", padx=6)
        self.talk_button = ttk.Button(controls, text="Hold to talk")
        self.talk_button.pack(side="left", padx=(0, 12))
        self.talk_button.bind("<ButtonPress-1>", self._ptt_press)
        self.talk_button.bind("<ButtonRelease-1>", self._ptt_release)
        voice_controls = ttk.Frame(composer, style="Surface.TFrame")
        voice_controls.pack(fill="x", pady=(6, 0))
        self.realtime_check = ttk.Checkbutton(voice_controls, text="Continuous conversation", variable=self.realtime, command=self._toggle_realtime)
        self.realtime_check.pack(side="left")
        self.talk_hint_label = ttk.Label(voice_controls, textvariable=self.talk_hint, style="SurfaceHint.TLabel")
        self.talk_hint_label.pack(side="right", anchor="e")
        self.end_button = ttk.Button(controls, text="End session", command=self._disconnect, state="disabled")
        self.end_button.pack(side="right")
        composer.bind("<Configure>", lambda event: self.talk_hint_label.configure(wraplength=max(140, event.width - 250)))

    def _build_settings(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(1, weight=1)
        ttk.Label(parent, text="Model profiles", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.profile_intro_label = ttk.Label(
            parent,
            text="Profiles store provider names and model IDs. API keys remain in Windows Credential Manager.",
            style="Hint.TLabel",
            wraplength=850,
        )
        self.profile_intro_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 10))
        profile_box = ttk.Frame(parent, style="Card.TFrame", padding=10)
        profile_box.grid(row=2, column=0, columnspan=2, sticky="ew")
        profile_box.columnconfigure(0, weight=1)
        profile_box.rowconfigure(0, weight=1)
        self.profile_tree = ttk.Treeview(profile_box, columns=("provider", "state"), show="tree headings", height=7, selectmode="browse")
        self.profile_tree.heading("#0", text="Profile")
        self.profile_tree.heading("provider", text="Provider spec")
        self.profile_tree.heading("state", text="Status")
        self.profile_tree.column("#0", width=180, minwidth=130)
        self.profile_tree.column("provider", width=440, minwidth=220)
        self.profile_tree.column("state", width=145, stretch=False)
        self.profile_tree.grid(row=0, column=0, sticky="nsew")
        profile_scroll = ttk.Scrollbar(profile_box, orient="vertical", command=self.profile_tree.yview)
        profile_scroll.grid(row=0, column=1, sticky="ns")
        self.profile_tree.configure(yscrollcommand=profile_scroll.set)
        self.profile_tree.bind("<<TreeviewSelect>>", self._profile_selected)
        self.profile_tree.bind("<Double-1>", self._profile_edit)
        self.profile_tree.bind("<Return>", self._profile_edit)
        self.profile_tree.bind("<F2>", self._profile_edit)
        profile_actions = ttk.Frame(profile_box)
        profile_actions.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.profile_action_buttons = {}
        action_specs = (("add", "Add profile", self._profile_add), ("edit", "Edit", self._profile_edit),
                        ("test", "Test connection", self._profile_test), ("default", "Set default", self._profile_default),
                        ("toggle", "Disable", self._profile_toggle), ("delete", "Delete", self._profile_delete))
        for column in range(3):
            profile_actions.columnconfigure(column, weight=1)
        for index, (key, label, callback) in enumerate(action_specs):
            button = ttk.Button(profile_actions, text=label, command=callback,
                                style="Destructive.TButton" if key == "delete" else "TButton")
            button.grid(row=index // 3, column=index % 3, sticky="ew", padx=(0, 5), pady=2)
            self.profile_action_buttons[key] = button
        self.profile_test_button = self.profile_action_buttons["test"]
        self.profile_status = tk.StringVar(self.root, "Select a profile to manage it.")
        self.profile_status_label = ttk.Label(profile_box, textvariable=self.profile_status,
                                              style="Hint.TLabel", wraplength=850)
        self.profile_status_label.grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(7, 0))
        ttk.Label(parent, text="Session models", style="Section.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", pady=(18, 8))
        for row, label, variable, values in (
            (4, "Planner", self.provider, ()),
            (5, "Safety checker", self.decider, ("local", "openai:gpt-6-luna", "structured:openrouter:google/gemini-3.1-flash-lite")),
            (6, "Live provider", self.live_provider, ("gemini-live:gemini-4-live", "openai-realtime:gpt-4o-realtime-preview")),
        ):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=5)
            entry = ttk.Combobox(parent, textvariable=variable, values=values)
            entry.grid(row=row, column=1, sticky="ew", pady=5)
            self._session_widgets.append((entry, "normal"))
        ttk.Label(parent, text="Voice", style="Section.TLabel").grid(row=7, column=0, columnspan=2, sticky="w", pady=(18, 8))
        voice_row = ttk.Frame(parent)
        voice_row.grid(row=8, column=0, columnspan=2, sticky="w")
        speech_check = ttk.Checkbutton(voice_row, text="Speak replies", variable=self.speech,
                                       command=self._toggle_speech)
        speech_check.pack(side="left", padx=(0, 24))
        voice_options = ttk.Frame(parent)
        voice_options.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        ttk.Label(voice_options, text="Engine").pack(side="left", padx=(0, 6))
        self.speech_engine_choice = ttk.Combobox(voice_options, textvariable=self.speech_engine, state="readonly", width=12,
                                                 values=("system", "openai"))
        self.speech_engine_choice.pack(side="left", padx=(0, 16))
        self.speech_engine_choice.bind("<<ComboboxSelected>>", self._speech_engine_changed)
        ttk.Label(voice_options, text="Voice name").pack(side="left", padx=(0, 6))
        self.speech_voice_choice = ttk.Combobox(voice_options, textvariable=self.tts_voice, width=18)
        self.speech_voice_choice.pack(side="left", padx=(0, 16))
        self._speech_engine_changed()
        ttk.Label(voice_options, text="Rate").pack(side="left", padx=(0, 6))
        rate_choice = ttk.Spinbox(voice_options, textvariable=self.speech_rate, from_=0.0, to=1.0,
                                  increment=0.1, width=5)
        rate_choice.pack(side="left")
        self._session_widgets.extend(((self.speech_engine_choice, "readonly"),
                                      (self.speech_voice_choice, "normal"), (rate_choice, "normal")))
        ttk.Label(parent, text="Microphone input starts only while you hold to talk or use Live. Voice name accepts an installed SAPI name or an OpenAI voice; blank uses the default.",
                  style="Hint.TLabel").grid(row=10, column=0, columnspan=2, sticky="w", pady=(5, 0))
        ttk.Label(parent, text="Keyboard shortcuts", style="Section.TLabel").grid(row=11, column=0, columnspan=2, sticky="w", pady=(18, 8))
        for row, label, variable in ((12, "Show Freefall", self.show_hotkey), (13, "Hold to talk", self.ptt_hotkey)):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=5)
            ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky="ew", pady=5)
        ttk.Label(parent, text="Hold the talk shortcut or the button, then release to send your speech.",
                  style="Hint.TLabel", wraplength=780).grid(row=14, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(parent, text="API keys", style="Section.TLabel").grid(row=15, column=0, columnspan=2, sticky="w", pady=(18, 8))
        credentials = ttk.Frame(parent)
        credentials.grid(row=16, column=0, columnspan=2, sticky="ew")
        ttk.Combobox(credentials, textvariable=self.key_vendor, state="readonly", width=17,
                     values=("openrouter", "openai", "anthropic", "gemini", "openai-compatible", "typesafe", "deepgram", "dashscope")).pack(side="left", padx=(0, 8))
        ttk.Entry(credentials, textvariable=self.key, show="•").pack(side="left", fill="x", expand=True)
        ttk.Button(credentials, text="Save key", command=self._save_key).pack(side="left", padx=6)
        ttk.Button(credentials, text="Forget key", command=self._forget_key).pack(side="left")
        ttk.Label(parent, text="Saved keys stay in Windows Credential Manager.", style="Hint.TLabel").grid(
            row=17, column=0, columnspan=2, sticky="w", pady=(6, 8))
        ttk.Label(parent, text="Safety", style="Section.TLabel").grid(row=18, column=0, columnspan=2, sticky="w", pady=(8, 5))
        confirmations = ttk.Checkbutton(parent, text="Ask before sending, deleting, paying or entering a password",
                                        variable=self.confirm_risky)
        confirmations.grid(row=19, column=0, columnspan=2, sticky="w", pady=4)
        tolerance_row = ttk.Frame(parent)
        tolerance_row.grid(row=20, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(tolerance_row, text="Pointer tolerance").pack(side="left", padx=(0, 12))
        tolerance_choice = ttk.Combobox(tolerance_row, textvariable=self.pointer_tolerance, state="readonly", width=14,
                                        values=("sensitive", "standard", "assistive"))
        tolerance_choice.pack(side="left")
        self._session_widgets.extend(((confirmations, "normal"), (tolerance_choice, "readonly")))
        ttk.Button(parent, text="Save settings", style="Accent.TButton", command=self._save_preferences).grid(row=21, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def _speech_engine_changed(self, _event=None) -> None:
        if self.speech_engine.get() == "openai":
            values = ("", "alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer")
        else:
            values = ("", *getattr(self, "_system_voice_names", ()))
        self.speech_voice_choice.configure(values=values)
        if self.tts_voice.get() not in values:
            self.tts_voice.set("")

    def _show_settings(self) -> None:
        self.main_notebook.select(self.settings_tab)

    def _new_task(self) -> None:
        """Return to the composer without changing its draft or prior transcript."""
        self.main_notebook.select(self.workspace_tab)
        self.task.focus_set()
        if self._task_is_active():
            self.status.set("Pause the current task before sending a new one. Your draft is kept.")
        else:
            self.status.set("Describe your next task below. Ctrl+Enter sends it.")

    def _profile_data(self) -> dict:
        from .windows_model_profiles import load_profiles_with_error

        data, error = load_profiles_with_error(self._app.model_profiles_path())
        self._model_profiles_error = error
        return data

    def _store_profiles(self, value: dict) -> None:
        from .windows_model_profiles import save_profiles

        self._model_profiles = save_profiles(self._app.model_profiles_path(), value)
        self._model_profiles_error = None
        self._refresh_profile_views()

    def _refresh_profile_views(self) -> None:
        data = getattr(self, "_model_profiles", None)
        if data is None:
            self._model_profiles = data = self._profile_data()
        if hasattr(self, "profile_tree"):
            selected = self.profile_tree.selection()
            selected_name = selected[0] if selected else ""
            for item in self.profile_tree.get_children():
                self.profile_tree.delete(item)
            for profile in data["profiles"]:
                is_default = profile["name"] == data["default"]
                is_active = profile["enabled"] and profile["spec"] == self.provider.get()
                state = "Default" if is_default else ("Enabled" if profile["enabled"] else "Disabled")
                if is_active:
                    state += " · Active"
                self.profile_tree.insert("", "end", iid=profile["name"], text=profile["name"],
                                         values=(profile["spec"], state))
            if selected_name and self.profile_tree.exists(selected_name):
                self.profile_tree.selection_set(selected_name)
        if hasattr(self, "quick_profile"):
            active = [p["name"] for p in data["profiles"] if p["enabled"]]
            self.quick_profile.configure(values=active)
            current = next((p["name"] for p in data["profiles"] if p["enabled"] and p["spec"] == self.provider.get()),
                           self.provider.get())
            self.quick_profile.set(current)
            active_profiles = [profile for profile in data["profiles"] if profile["enabled"]]
            self.quick_profile.configure(state="readonly" if active_profiles else "disabled")
        if hasattr(self, "profile_action_buttons"):
            self._update_profile_actions()
        if hasattr(self, "profile_status") and not data["profiles"] and not getattr(self, "_model_profiles_error", None):
            self.profile_status.set("No profiles yet. Add a profile to enable quick switching.")
        if hasattr(self, "profile_status") and getattr(self, "_model_profiles_error", None):
            self.profile_status.set("The model profile file could not be loaded. Add a profile to replace it.")

    def _update_profile_actions(self) -> None:
        profile = self._selected_profile()
        for key in ("edit", "test", "default", "toggle", "delete"):
            self.profile_action_buttons[key].configure(state="normal" if profile else "disabled")
        if profile:
            self.profile_action_buttons["toggle"].configure(text="Disable" if profile["enabled"] else "Enable")
            can_set_default = profile["enabled"] and profile["name"] != self._model_profiles["default"]
            self.profile_action_buttons["default"].configure(state="normal" if can_set_default else "disabled")
            self.profile_status.set(
                f"{profile['name']} · {profile['spec']} · "
                f"{'Enabled' if profile['enabled'] else 'Disabled'}"
                f"{' · Active' if profile['enabled'] and profile['spec'] == self.provider.get() else ''}"
                f"{' · Default' if profile['name'] == self._model_profiles['default'] else ''}"
            )
        elif not self._model_profiles["profiles"] and not getattr(self, "_model_profiles_error", None):
            self.profile_status.set("No profiles yet. Add a profile to enable quick switching.")
        else:
            self.profile_action_buttons["default"].configure(state="disabled")
            self.profile_status.set("Select a profile to manage it.")
        if getattr(self, "_profile_test_inflight", None):
            self.profile_action_buttons["test"].configure(state="disabled", text="Testing…")
        else:
            self.profile_action_buttons["test"].configure(text="Test connection")

    def _selected_profile(self) -> dict | None:
        if not hasattr(self, "profile_tree"):
            return None
        selection = self.profile_tree.selection()
        return next((p for p in self._model_profiles["profiles"] if selection and p["name"] == selection[0]), None)

    def _profile_selected(self, _event=None) -> None:
        profile = self._selected_profile()
        if profile:
            self.status.set(f"{profile['name']}: {profile['spec']}")
        self._update_profile_actions()

    def _profile_add(self) -> None:
        self._profile_dialog()

    def _profile_edit(self, _event=None) -> None:
        profile = self._selected_profile()
        if not profile:
            messagebox.showinfo("Model profiles", "Select a profile to edit.", parent=self.root)
            return
        self._profile_dialog(profile)

    def _profile_dialog(self, profile: dict | None = None) -> None:
        from .windows_model_profiles import PROFILE_VENDORS, replace_profile, upsert

        dialog = tk.Toplevel(self.root)
        dialog.title("Edit model profile" if profile else "Add model profile")
        dialog.transient(self.root)
        dialog.resizable(True, False)
        dialog.minsize(480, 205)
        body = ttk.Frame(dialog, padding=20)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        initial_spec = profile["spec"] if profile else self.provider.get()
        initial_vendor, initial_model = split_spec(initial_spec)
        if initial_vendor not in PROFILE_VENDORS:
            initial_vendor, initial_model = "openai", ""
        name = tk.StringVar(dialog, profile["name"] if profile else "")
        provider = tk.StringVar(dialog, initial_vendor)
        model_id = tk.StringVar(dialog, initial_model)
        ttk.Label(body, text="Profile name", underline=8).grid(row=0, column=0, sticky="w", padx=(0, 18), pady=5)
        name_entry = ttk.Entry(body, textvariable=name, width=38)
        name_entry.grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Label(body, text="Provider", underline=3).grid(row=1, column=0, sticky="w", padx=(0, 18), pady=5)
        provider_choice = ttk.Combobox(body, textvariable=provider, state="readonly",
                                       values=tuple(sorted(PROFILE_VENDORS)), width=22)
        provider_choice.grid(row=1, column=1, sticky="ew", pady=5)
        ttk.Label(body, text="Model ID", underline=0).grid(row=2, column=0, sticky="w", padx=(0, 18), pady=5)
        model_entry = ttk.Entry(body, textvariable=model_id, width=38)
        model_entry.grid(row=2, column=1, sticky="ew", pady=5)
        help_label = ttk.Label(
            body,
            text=("Enter the model ID shown by the provider. Use demo for the offline fake provider. "
                  "ChatGPT and Codex can leave this blank."),
            style="Hint.TLabel",
            wraplength=560,
        )
        help_label.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 12))

        def focus(widget: tk.Widget) -> str:
            widget.focus_set()
            return "break"

        for sequence, widget in (("<Alt-KeyPress-n>", name_entry), ("<Alt-KeyPress-v>", provider_choice),
                                 ("<Alt-KeyPress-m>", model_entry)):
            dialog.bind(sequence, lambda _event, target=widget: focus(target))

        def save() -> None:
            try:
                spec = f"{provider.get()}:{model_id.get().strip()}"
                previous = next((item for item in self._model_profiles["profiles"]
                                 if profile and item["name"] == profile["name"]), None)
                if profile:
                    updated = replace_profile(self._model_profiles, profile["name"], name.get(), spec)
                else:
                    updated = upsert(self._model_profiles, name.get(), spec)
                active = bool(previous and previous["enabled"] and self.provider.get() == previous["spec"])
                self._store_profiles(updated)
                if active:
                    self.provider.set(spec)
                    self._persist_model_selection()
                self._refresh_profile_views()
                self.profile_tree.selection_set(name.get().strip())
                self.profile_tree.focus(name.get().strip())
                self._profile_selected()
                self.status.set(f"Model profile saved: {name.get().strip()}")
            except (OSError, ValueError) as exc:
                self.status.set(f"Could not save model profile: {exc}")
                messagebox.showerror("Could not save model profile", str(exc), parent=dialog)
                return
            dialog.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
        ttk.Button(buttons, text="Save profile", style="Accent.TButton", command=save).pack(side="right", padx=8)
        name_entry.bind("<Return>", lambda _event: save())
        model_entry.bind("<Return>", lambda _event: save())

        def focus_and_close() -> str:
            dialog.destroy()
            return "break"

        dialog.bind("<Escape>", lambda _event: focus_and_close())

        def resize_help(event) -> None:
            if event.widget is dialog:
                help_label.configure(wraplength=max(260, event.width - 40))

        dialog.bind("<Configure>", resize_help, add="+")
        dialog.grab_set()
        dialog.after_idle(name_entry.focus_set)

    def _quick_profile_selected(self, _event=None) -> None:
        selected = self.quick_profile.get()
        profile = next((p for p in self._model_profiles["profiles"] if p["name"] == selected and p["enabled"]), None)
        if profile:
            previous = self.provider.get()
            try:
                self.provider.set(profile["spec"])
                self._persist_model_selection()
            except (OSError, ValueError) as exc:
                self.provider.set(previous)
                self._refresh_profile_views()
                self.status.set(f"Could not activate {profile['name']}: {exc}")
                messagebox.showerror("Could not activate model", str(exc), parent=self.root)
                return
            self._refresh_profile_views()
            self.status.set(f"Active model: {profile['name']}")

    def _persist_model_selection(self) -> None:
        saved = self._app._saved_preferences()
        saved.pop("provider", None)
        saved.pop("decider", None)
        self._app.save_preferences(self.provider.get(), self.decider.get(), **saved)

    def _profile_default(self) -> None:
        profile = self._selected_profile()
        if not profile:
            messagebox.showinfo("Model profiles", "Select a profile first.", parent=self.root)
            return
        try:
            from .windows_model_profiles import set_default

            self._store_profiles(set_default(self._model_profiles, profile["name"]))
            self.provider.set(profile["spec"])
            self._persist_model_selection()
            self._refresh_profile_views()
            self.status.set(f"Default model set to {profile['name']}")
        except (OSError, ValueError) as exc:
            messagebox.showerror("Cannot set default", str(exc), parent=self.root)
            self.status.set(f"Could not set default model: {exc}")

    def _profile_toggle(self) -> None:
        profile = self._selected_profile()
        if not profile:
            messagebox.showinfo("Model profiles", "Select a profile first.", parent=self.root)
            return
        from .windows_model_profiles import upsert

        was_active = profile["enabled"] and self.provider.get() == profile["spec"]
        try:
            self._store_profiles(upsert(self._model_profiles, profile["name"], profile["spec"],
                                         enabled=not profile["enabled"]))
            if was_active:
                self._restore_active_profile()
            state = "enabled" if not profile["enabled"] else "disabled"
            active = next((item["name"] for item in self._model_profiles["profiles"]
                           if item["enabled"] and item["spec"] == self.provider.get()), "Demo")
            self.status.set(f"Model profile {profile['name']} {state}. Active model: {active}")
        except (OSError, ValueError) as exc:
            self.status.set(f"Could not change {profile['name']}: {exc}")
            messagebox.showerror("Could not change model profile", str(exc), parent=self.root)

    def _profile_delete(self) -> None:
        profile = self._selected_profile()
        if not profile:
            messagebox.showinfo("Model profiles", "Select a profile first.", parent=self.root)
            return
        if not messagebox.askyesno("Delete model profile", f"Delete {profile['name']}?", parent=self.root):
            return
        from .windows_model_profiles import remove

        was_active = self.provider.get() == profile["spec"]
        try:
            self._store_profiles(remove(self._model_profiles, profile["name"]))
            if was_active:
                self._restore_active_profile()
            active = next((item["name"] for item in self._model_profiles["profiles"]
                           if item["enabled"] and item["spec"] == self.provider.get()), "Demo")
            self.status.set(f"Model profile deleted: {profile['name']}. Active model: {active}")
        except (OSError, ValueError) as exc:
            self.status.set(f"Could not delete {profile['name']}: {exc}")
            messagebox.showerror("Could not delete model profile", str(exc), parent=self.root)

    def _restore_active_profile(self) -> None:
        """Keep the active planner usable after disabling or deleting it."""
        enabled = [profile for profile in self._model_profiles["profiles"] if profile["enabled"]]
        if enabled:
            chosen = next(
                (profile for profile in enabled if profile["name"] == self._model_profiles["default"]),
                enabled[0],
            )
            self.provider.set(chosen["spec"])
            self.status.set(f"Active model: {chosen['name']}")
        else:
            # Profiles are optional. Leave the application launchable offline
            # when the last enabled profile is removed.
            self.provider.set("fake:demo")
            self.status.set("No enabled model profile; using the offline Demo model.")
        self._persist_model_selection()
        self._refresh_profile_views()

    def _profile_test(self) -> None:
        profile = self._selected_profile()
        if not profile:
            messagebox.showinfo("Model profiles", "Select a profile first.", parent=self.root)
            return
        if getattr(self, "_profile_test_inflight", None):
            self.status.set("A model connection test is already running.")
            return
        self._profile_test_token = getattr(self, "_profile_test_token", 0) + 1
        token = self._profile_test_token
        self._profile_test_inflight = (token, profile["name"])
        self._update_profile_actions()
        self.status.set(f"Testing {profile['name']}...")
        self.profile_status.set(f"Testing {profile['name']}...")

        def run() -> None:
            try:
                result = self._app.test_model_connection(profile["spec"])
            except Exception as exc:
                result = f"Connection failed: {exc}"
            self.events.put(("profile-test", (token, profile["name"], result)))

        threading.Thread(target=run, name="freefall-model-test", daemon=True).start()

    def _task_tree(self, parent: ttk.Notebook, label: str) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        parent.add(frame, text=label)
        tree = ttk.Treeview(frame, columns=("state",), selectmode="browse", height=6)
        tree.heading("#0", text="Task")
        tree.heading("state", text="Status")
        tree.column("#0", width=135, minwidth=90)
        tree.column("state", width=65, minwidth=60, stretch=False)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        tree.bind("<<TreeviewSelect>>", lambda _event: self._select_task(tree))
        return tree

    @staticmethod
    def _text_view(parent: ttk.Frame, family: str, size: int) -> tk.Text:
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        view = tk.Text(frame, state="disabled", wrap="word", font=(family, size), height=7, relief="flat", padx=7, pady=6)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=view.yview)
        view.configure(yscrollcommand=scroll.set)
        view.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return view

    @staticmethod
    def _append_text(widget: tk.Text, text: str, *, replace: bool = False) -> None:
        widget.configure(state="normal")
        if replace:
            widget.delete("1.0", "end")
        widget.insert("end", text)
        lines = int(widget.index("end-1c").split(".")[0])
        if lines > 600:
            widget.delete("1.0", f"{lines - 600}.0")
        widget.see("end")
        widget.configure(state="disabled")

    def _update_hints(self) -> None:
        self.mode_hint.set({"dry-run": "Plan only", "background": "Selected app only",
                            "drive": "Control devices · Esc twice pauses", "guide": "Guided steps"}[self.mode.get()])
        self.capture_hint.set("App only" if self.capture.get() == "app" else "Screen")
        self.talk_hint.set(f"Ctrl+Enter sends a task · Hold {self.ptt_hotkey.get()} to talk")

    def _refresh_tasks(self) -> None:
        for tree in (self.active_tree, self.history_tree):
            children = tree.get_children()
            if children:
                tree.delete(*children)
        for key, record in reversed(tuple(self._tasks.items())):
            state = str(record.get("state", "queued"))
            historical = state == "done" or record.get("dismissed") or record["session"] != self._session_number
            tree = self.history_tree if historical else self.active_tree
            label = {"active": "Working", "queued": "Queued", "stopped": "Paused", "done": "Finished"}.get(state, state.title())
            tree.insert("", "end", iid=key, text=str(record.get("title", "Untitled task")), values=(label,))
            if key == self._selected_task:
                tree.selection_set(key)
        self._render_steps()
        self._task_buttons()

    def _select_task(self, tree: ttk.Treeview) -> None:
        selected = tree.selection()
        if selected and selected[0] in self._tasks:
            self._selected_task = selected[0]
            self._render_steps()
            self._task_buttons()

    def _render_steps(self) -> None:
        record = self._tasks.get(self._selected_task or "")
        if not record:
            return
        self.task_title.set(str(record.get("title", "Task")))
        notes = record.get("notes", [])
        if not isinstance(notes, list):
            notes = [str(notes)]
        items = list(dict.fromkeys(str(item) for item in [*record.get("steps", []), *notes] if item))
        self._append_text(self.steps, "\n\n".join(f"{i}. {item}" for i, item in enumerate(items, 1))
                          or "Steps will appear here as the task progresses.", replace=True)

    def _task_buttons(self) -> None:
        record = self._tasks.get(self._selected_task or "")
        enabled = bool(record and self._worker_ready and self._running() and not (self._closing or self._disconnecting))
        self.activate_button.configure(state="normal" if enabled else "disabled")
        current = enabled and record["session"] == self._session_number
        for button in (self.finish_button, self.dismiss_button):
            button.configure(state="normal" if current else "disabled")

    def _task_is_active(self) -> bool:
        return any(record.get("session") == self._session_number
                   and record.get("state") in {"active", "queued"}
                   for record in self._tasks.values())


class DesktopController(DesktopLayout):
    def __init__(self, root: tk.Tk, *, hotkeys: tuple[str, str] | None = None) -> None:
        from . import windows_app as app
        from .windows_shell import DEFAULT_HOTKEY, DEFAULT_TALK_HOTKEY, NativeShell, parse_hotkey

        self._app, self.root = app, root
        root.title("Freefall")
        root.geometry("1080x850")
        root.minsize(760, 640)
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.process: subprocess.Popen[str] | None = None
        self._write_lock = threading.Lock()
        self._closing = self._disconnecting = self._destroyed = False
        self._worker_ready = self._stop_requested = self._drive_consent = False
        self._worker_error: str | None = None
        self._initial_task = ""
        self._ptt_held = self._audio_started = False
        self._confirmation_dialog = self._confirmation_timer = self._confirmation = None
        self._profile_test_token = 0
        self._profile_test_inflight = None
        self._confirmations: deque[dict] = deque()
        self._drain_timer = self._shutdown_timer = None
        self._tasks: dict[str, dict] = {}
        self._selected_task: str | None = None
        self._session_number = 0
        self._session_started = None
        self._frame_region = self._frame_size = None
        self._clock, self._targets = {}, {}
        self._target_refreshing = False
        self._ptt_bindings = None
        self._ptt_release_bindings = ()
        self._session_widgets = []
        saved = app._saved_preferences()
        defaults = app.load_config()
        provider, decider = app.initial_preferences()
        from .windows_model_profiles import load_profiles_with_error

        self._model_profiles, self._model_profiles_error = load_profiles_with_error(app.model_profiles_path())
        if not saved.get("provider") and self._model_profiles["default"]:
            default_profile = next((item for item in self._model_profiles["profiles"]
                                    if item["name"] == self._model_profiles["default"] and item["enabled"]), None)
            if default_profile:
                provider = default_profile["spec"]
        self.provider, self.decider = tk.StringVar(root, provider), tk.StringVar(root, decider)
        self.live_provider = tk.StringVar(root, saved.get("live_provider", defaults.live_provider))
        self.mode = tk.StringVar(root, saved.get("mode", "dry-run"))
        self.live = tk.BooleanVar(root, self.mode.get() == "drive")
        self.capture = tk.StringVar(root, saved.get("capture", "screen"))
        self.mode_label = tk.StringVar(root, self._label(MODES, self.mode.get()))
        self.capture_label = tk.StringVar(root, self._label(CAPTURES, self.capture.get()))
        self._accepted_mode = self.mode.get()
        self._pending_mode = None
        self.realtime = tk.BooleanVar(root, saved.get("realtime", False))
        self.speech = tk.BooleanVar(root, saved.get("speech", False))
        self.speech_engine = tk.StringVar(root, saved.get("speech_voice", "system"))
        self.tts_voice = tk.StringVar(root, saved.get("tts_voice", ""))
        self.speech_rate = tk.DoubleVar(root, saved.get("speech_rate", 0.5))
        self.confirm_risky = tk.BooleanVar(root, saved.get("confirmations", defaults.confirmations))
        self.pointer_tolerance = tk.StringVar(root, saved.get("pointer_tolerance", "standard"))
        try:
            from .windows_audio import system_voice_names

            self._system_voice_names = system_voice_names()
        except Exception:
            self._system_voice_names = ()
        self.display = tk.StringVar(root, str(saved.get("display", 1)))
        self.target = tk.StringVar(root, str(saved.get("target") or ""))
        show_hotkey, ptt_hotkey = hotkeys or (
            saved.get("show_hotkey", DEFAULT_HOTKEY), saved.get("ptt_hotkey", DEFAULT_TALK_HOTKEY)
        )
        self.show_hotkey = tk.StringVar(root, show_hotkey)
        self.ptt_hotkey = tk.StringVar(root, ptt_hotkey)
        if parse_hotkey(self.show_hotkey.get()) == parse_hotkey(self.ptt_hotkey.get()):
            self.ptt_hotkey.set(DEFAULT_TALK_HOTKEY)
            if parse_hotkey(self.show_hotkey.get()) == parse_hotkey(DEFAULT_TALK_HOTKEY):
                self.show_hotkey.set(DEFAULT_HOTKEY)
        self.key, self.key_vendor = tk.StringVar(root), tk.StringVar(root, "openrouter")
        self.status = tk.StringVar(root, "Ready when you are")
        self.session_clock = tk.StringVar(root, "No session")
        self.mode_hint, self.capture_hint = tk.StringVar(root), tk.StringVar(root)
        self.task_title = tk.StringVar(root, "Select a task to see its steps")
        self.talk_hint = tk.StringVar(root)
        self._build_ui()
        if self._model_profiles_error:
            self.status.set("The model profile file could not be loaded. Add a profile to replace it.")
        self.refresh_displays()
        try:
            self._bind_ptt(self.ptt_hotkey.get())
        except (ValueError, tk.TclError):
            self.ptt_hotkey.set(DEFAULT_TALK_HOTKEY)
            self._bind_ptt(DEFAULT_TALK_HOTKEY)
        self.overlay = None
        try:
            from .windows_overlay import CompanionOverlay

            self.overlay = CompanionOverlay(root)
            self.overlay.status("Idle")
        except (OSError, RuntimeError, tk.TclError) as exc:
            self.log_line(f"The desktop companion could not open: {exc}")
        self.shell = NativeShell(self._shell_event, hotkey=self.show_hotkey.get(), talk_hotkey=self.ptt_hotkey.get())
        if not self.shell.start():
            self.log_line(f"System tray unavailable: {self.shell.status}")
            self.status.set("Freefall stays open because its tray icon is unavailable.")
        root.protocol("WM_DELETE_WINDOW", self._hide)
        root.bind("<Control-Return>", self._submit_shortcut, add="+")
        root.bind("<FocusOut>", self._focus_out, add="+")
        root.bind("<Unmap>", self._unmap, add="+")
        self.refresh_targets()
        self._drain_timer = root.after(75, self._drain_events)

    def _running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def _shell_event(self, action: str) -> None:
        self.events.put(("shell", action))

    def refresh_displays(self) -> None:
        from .capture.displays import list_displays

        try:
            values = tuple(str(i + 1) for i in range(len(list_displays()))) or ("1",)
        except (OSError, RuntimeError):
            values = ("1",)
        self.display_choice.configure(values=values)
        if self.display.get() not in values:
            self.display.set(values[0])

    def refresh_targets(self) -> None:
        if self._target_refreshing or self._running() or self._closing:
            return
        self._target_refreshing = True
        self.refresh_button.configure(state="disabled")

        def discover() -> None:
            try:
                from .windows_accessibility import list_targets

                self.events.put(("targets", [t for t in list_targets() if t.pid != os.getpid()]))
            except Exception as exc:
                self.events.put(("targets_error", str(exc)))

        threading.Thread(target=discover, name="freefall-apps", daemon=True).start()

    def _apply_targets(self, targets: list) -> None:
        previous = self._targets.get(self.target.get())
        query = self.target.get()
        self._targets = {f"{t.name} · {t.pid}": t for t in targets}
        self.target_choice.configure(values=tuple(self._targets))
        for label, target in self._targets.items():
            if (previous is not None and (target.pid, target.start_time) == (previous.pid, previous.start_time)
                    or previous is None and query.casefold() in {target.name.casefold(), str(target.pid)}):
                self.target.set(label)
                break
        else:
            if previous is not None:
                self.target.set(previous.name)
        self._target_refreshing = False
        self.refresh_button.configure(state="disabled" if self._running() else "normal")

    def _target_value(self, *, for_preferences: bool = False) -> int | str | None:
        target = self._targets.get(self.target.get())
        if target is not None:
            return target.name if for_preferences else target.pid
        return self._app.normalize_target(self.target.get())

    def _capture_selected(self, _event=None) -> None:
        self.capture.set(CAPTURES[self.capture_label.get()])
        self._update_hints()

    def _confirm_drive(self) -> bool:
        if self.mode.get() != "drive":
            return True
        if split_spec(self.provider.get())[0] == "fake":
            messagebox.showinfo("Choose a model", "Choose a connected planner in Settings to control your computer.", parent=self.root)
            return False
        if not self._drive_consent:
            self._drive_consent = messagebox.askokcancel(
                "Allow computer control?", "Freefall will use your mouse and keyboard for this session. "
                "Your input pauses it, and pressing Esc twice stops the current task. Allow control?", parent=self.root)
        return self._drive_consent

    def _mode_selected(self, _event=None) -> None:
        selected = MODES[self.mode_label.get()]
        self.mode.set(selected)
        try:
            if selected == "background" and self._target_value() is None:
                raise ValueError("Choose an app before using In the app mode.")
            if selected == "drive" and not self._confirm_drive():
                self.mode.set(self._accepted_mode)
                self.mode_label.set(self._label(MODES, self._accepted_mode))
                return
            if selected != "drive":
                self._drive_consent = False
            if self._running():
                self._send(dict(type="set_mode", mode=selected, drive_consent=self._drive_consent))
                self._pending_mode = selected
        except (ValueError, OSError) as exc:
            self.mode.set(self._accepted_mode)
            self.mode_label.set(self._label(MODES, self._accepted_mode))
            if isinstance(exc, OSError):
                self._report_error(str(exc))
            else:
                self.status.set(str(exc))
            return
        if not self._running():
            self._accepted_mode = selected
        self.live.set(selected == "drive")
        self._update_hints()
        self._set_controls()

    def _key_name(self) -> str:
        names = Config().key_envs.get(self.key_vendor.get(), [])
        if not names:
            raise ValueError("Choose a key provider first.")
        return names[0]

    def _save_key(self) -> None:
        from .windows_credentials import set_key

        try:
            set_key(self._key_name(), self.key.get())
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("Could not save key", str(exc), parent=self.root)
            return
        self.key.set("")
        self.status.set("Key saved in Windows Credential Manager")

    def _forget_key(self) -> None:
        from .windows_credentials import delete_key

        try:
            delete_key(self._key_name())
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("Could not forget key", str(exc), parent=self.root)
            return
        self.key.set("")
        self.status.set("Saved key removed")

    def log_line(self, text: str) -> None:
        text = self._app._ANSI.sub("", str(text)).rstrip("\r\n")
        if text:
            self._append_text(self.log, text + "\n")

    def _bind_ptt(self, value: str) -> None:
        from .windows_shell import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse_hotkey

        bindings = self._app.hotkey_bindings(value)
        if self._ptt_bindings:
            for binding in (*self._ptt_bindings, *self._ptt_release_bindings):
                self.root.unbind(binding)
        self.root.bind(bindings[0], self._ptt_press)
        self.root.bind(bindings[1], self._ptt_release)
        parsed = parse_hotkey(value)
        released_modifiers = []
        for bit, names in ((MOD_CONTROL, ("Control_L", "Control_R")),
                           (MOD_ALT, ("Alt_L", "Alt_R")),
                           (MOD_SHIFT, ("Shift_L", "Shift_R"))):
            if parsed.modifiers & bit:
                released_modifiers.extend(f"<KeyRelease-{name}>" for name in names)
                for sequence in released_modifiers[-2:]:
                    self.root.bind(sequence, self._ptt_release)
        self._ptt_bindings = bindings
        self._ptt_release_bindings = tuple(released_modifiers)
        self._update_hints()

    def _save_preferences(self) -> None:
        from .windows_shell import NativeShell, parse_hotkey

        try:
            show, talk = parse_hotkey(self.show_hotkey.get()), parse_hotkey(self.ptt_hotkey.get())
            self._app.hotkey_bindings(talk.label)
            if show == talk:
                raise ValueError("Choose different shortcuts for showing Freefall and talking.")
            if talk.label == "Ctrl+Enter":
                raise ValueError("Ctrl+Enter sends a task. Choose another talk shortcut.")
            if not self.provider.get().strip() or not self.decider.get().strip():
                raise ValueError("Choose a planner and a safety checker.")
            self._app.build_request("Settings validation", self.provider.get(), self.decider.get(), display=int(self.display.get()),
                mode=self.mode.get(), capture=self.capture.get(), target=self._target_value(for_preferences=True),
                drive_consent=True, realtime=self.realtime.get(), speech=self.speech.get(),
                live_provider=self.live_provider.get(), speech_voice=self.speech_engine.get(),
                tts_voice=self.tts_voice.get(), speech_rate=self.speech_rate.get(),
                confirmations=self.confirm_risky.get(), pointer_tolerance=self.pointer_tolerance.get())
            old_shell = self.shell
            self._ptt_release()
            if show != old_shell.hotkey or talk != old_shell.talk_hotkey:
                old_shell.stop()
                candidate = NativeShell(self._shell_event, hotkey=show, talk_hotkey=talk)
                if not candidate.start():
                    detail = candidate.status
                    candidate.stop()
                    old_shell.start()
                    self.show_hotkey.set(old_shell.hotkey.label)
                    raise ValueError(detail)
                self.shell = candidate
            self.show_hotkey.set(show.label)
            self.ptt_hotkey.set(talk.label)
            self._bind_ptt(talk.label)
            self._app.save_preferences(self.provider.get(), self.decider.get(), mode=self.mode.get(), capture=self.capture.get(),
                                       target=self._target_value(for_preferences=True), display=int(self.display.get()),
                                       realtime=self.realtime.get(), speech=self.speech.get(),
                                       live_provider=self.live_provider.get(), speech_voice=self.speech_engine.get(),
                                       tts_voice=self.tts_voice.get(), speech_rate=self.speech_rate.get(),
                                       confirmations=self.confirm_risky.get(), pointer_tolerance=self.pointer_tolerance.get(),
                                       show_hotkey=show.label, ptt_hotkey=talk.label)
        except (OSError, ValueError, RuntimeError, tk.TclError) as exc:
            messagebox.showerror("Could not save settings", str(exc), parent=self.root)
            return
        self.status.set("Settings saved")

    def _set_controls(self) -> None:
        running = self._running()
        busy = self._closing or self._disconnecting or self._pending_mode is not None or running and not self._worker_ready
        task_busy = self._task_is_active()
        has_enabled_profiles = any(profile["enabled"] for profile in self._model_profiles["profiles"])
        self.quick_profile.configure(state="disabled" if running or self._closing or not has_enabled_profiles else "readonly")
        self.start_button.configure(state="disabled" if busy or task_busy else "normal")
        self.stop_button.configure(state="normal" if running and self._worker_ready and not busy and not self._stop_requested else "disabled")
        self.end_button.configure(state="normal" if running and not busy else "disabled")
        self.mode_choice.configure(state="disabled" if busy else "readonly")
        for widget, state in self._session_widgets:
            widget.configure(state="disabled" if running or self._closing else state)
        if self._target_refreshing:
            self.refresh_button.configure(state="disabled")
        self.talk_button.configure(state="normal" if not busy and not task_busy else "disabled")
        self.realtime_check.configure(state="normal" if not busy else "disabled")
        self._task_buttons()

    def _submit_shortcut(self, _event=None) -> str:
        self._start()
        return "break"

    def _start(self) -> None:
        if self._closing or self._disconnecting or self._pending_mode is not None or self._running() and not self._worker_ready:
            return
        if self._task_is_active():
            self.status.set("A task is already running. Pause it before starting another.")
            return
        text = self.task.get("1.0", "end").strip()
        if not text:
            self.status.set("Describe a task, or hold the talk button to speak.")
            self.task.focus_set()
            return
        if not self._confirm_drive():
            return
        if not self._running():
            self._initial_task = text
        try:
            self._worker_error = None
            if self._running():
                self._send(dict(type="text", text=text))
            else:
                self._begin_session(text)
        except (OSError, ValueError, RuntimeError) as exc:
            self._report_error(str(exc))
            messagebox.showerror("Could not start Freefall", str(exc), parent=self.root)
            self._set_controls()
            return
        self._stop_requested = False
        self.task.delete("1.0", "end")
        self._append_text(self.conversation, f"You\n{text}\n\n")
        self.status.set("Working on your task")
        self._set_controls()

    def _begin_session(self, text: str = "", *, microphone: bool = False) -> None:
        if self._running():
            return
        voice = microphone or self.realtime.get()
        request = self._app.build_request(text, self.provider.get(), self.decider.get(), display=int(self.display.get()),
                                         voice=voice, mode=self.mode.get(), capture=self.capture.get(), target=self._target_value(),
                                         drive_consent=self._drive_consent, realtime=self.realtime.get(), speech=self.speech.get(),
                                         live_provider=self.live_provider.get(), speech_voice=self.speech_engine.get(),
                                         tts_voice=self.tts_voice.get(), speech_rate=self.speech_rate.get(),
                                         confirmations=self.confirm_risky.get(), pointer_tolerance=self.pointer_tolerance.get())
        env = self._app.credential_environment(self.provider.get(), self.decider.get(), include_stt=True,
                                               include_live=True, include_speech=self.speech.get(),
                                               live_provider=self.live_provider.get())
        self._worker_error = None
        process = subprocess.Popen(self._app.worker_command(), cwd=Path.home(), env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                   errors="replace", bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.process = process
        self._worker_ready = self._stop_requested = self._disconnecting = False
        self._session_number += 1
        self._frame_region = self._frame_size = None
        self._clock = {}
        self._session_started = time.monotonic()
        threading.Thread(target=self._read_child, args=(process,), name="freefall-output", daemon=True).start()
        try:
            self._send(request)
        except OSError:
            if process.stdin:
                process.stdin.close()
            raise
        self.status.set("Connecting…")
        self._refresh_tasks()
        self._set_controls()

    def _read_child(self, process: subprocess.Popen[str]) -> None:
        try:
            if process.stdout is not None:
                for line in process.stdout:
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict):
                            raise ValueError
                    except ValueError:
                        self.events.put(("line", (process, line)))
                    else:
                        self.events.put(("worker", (process, event)))
        finally:
            self.events.put(("exit", (process, process.wait())))

    def _send(self, message: dict) -> None:
        with self._write_lock:
            process = self.process
            if process is None or process.stdin is None or process.poll() is not None:
                raise OSError("The session has ended. Send a task to reconnect.")
            try:
                process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
                process.stdin.flush()
            except (OSError, ValueError) as exc:
                raise OSError("The connection to this session has closed.") from exc

    def _handle_worker_event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "log":
            self.log_line(event.get("text", ""))
        elif kind == "confirm":
            self._answer_confirmation(event)
        elif kind == "protocol":
            self._handle_protocol(event.get("event"))
        elif kind == "frame":
            region, width, height = event.get("region"), event.get("width"), event.get("height")
            if (isinstance(region, (list, tuple)) and len(region) == 4
                    and all(type(v) in (int, float) and math.isfinite(v) for v in (*region, width, height))
                    and region[2] > 0 and region[3] > 0 and width > 0 and height > 0):
                self._frame_region, self._frame_size = tuple(region), (width, height)
        elif kind == "ready":
            self._worker_ready = True
            self._worker_error = None
            modes = event.get("modes")
            if isinstance(modes, list) and modes:
                labels = tuple(label for label, mode in MODES.items() if mode in modes)
                if labels:
                    self.mode_choice.configure(values=labels)
            self.status.set("Connected · ready for your next task")
            self._set_controls()
            if self._ptt_held:
                self._start_audio()
        elif kind == "exit":
            self.log_line(f"Session ended ({event.get('code', 0)}).")
        elif kind == "step":
            self._record_step(str(event.get("line", "")), event.get("task_id"))
            if event.get("ok") is False:
                self._report_error(str(event.get("error", "The step did not complete.")))
        elif kind == "guide":
            self._point(event, str(event.get("label", "")), global_coordinates=True)
        elif kind == "ink":
            self._overlay_call("draw", event.get("shape", "rect"), event.get("params", {}),
                               color=event.get("color", "#4285ff"), ttl_ms=event.get("ttl_ms", 1200),
                               region=event.get("region", self._frame_region),
                               frame_size=event.get("frame_size", self._frame_size))
        elif kind == "mode":
            self._handle_protocol(dict(type="computer.mode.updated", data=event))
        elif kind == "error":
            self._handle_protocol(dict(type="error", data=event))

    def _overlay_call(self, method: str, *args, **kwargs) -> None:
        if self.overlay is not None:
            try:
                getattr(self.overlay, method)(*args, **kwargs)
            except (OSError, ValueError, TypeError, tk.TclError) as exc:
                self.log_line(f"Companion: {exc}")

    def _report_error(self, message: str) -> None:
        """Keep a readable failure in the conversation as well as the overlay."""
        from .redact import redact

        detail = redact(self._app._ANSI.sub("", str(message))).strip() or "The task did not complete. Open Activity for details."
        if detail != self._worker_error:
            self._append_text(self.conversation, f"Error\n{detail}\n\n")
        self._worker_error = detail
        self.status.set(detail)
        self.log_line(detail)
        self._overlay_call("status", "Error", detail)

    def _point(self, target, label: str = "", *, global_coordinates: bool = False) -> None:
        if isinstance(target, dict):
            x, y = target.get("x"), target.get("y")
        elif isinstance(target, (list, tuple)) and len(target) >= 2:
            x, y = target[:2]
        else:
            return
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (x, y)):
            return
        if not global_coordinates:
            from .windows_overlay import map_frame_point

            x, y = map_frame_point(x, y, region=self._frame_region, frame_size=self._frame_size)
        self._overlay_call("point", x, y, label)

    def _handle_protocol(self, event) -> None:
        if not isinstance(event, dict) or not isinstance(event.get("data", {}), dict):
            return
        kind, data = event.get("type"), event.get("data", {})
        if kind == "computer.label.updated":
            label = str(data.get("label", "Ready"))
            if label.casefold() in {"error", "failed"} and self._worker_error:
                self.status.set(self._worker_error)
                self._overlay_call("status", label, self._worker_error)
                return
            if label.casefold() in {"listening", "idle"} and self._worker_error:
                # Session.plan emits its terminal Listening label after the
                # detailed error. Keep the actionable reason visible until
                # the user starts another task or the worker reconnects.
                self.status.set(self._worker_error)
                self._overlay_call("status", "Error", self._worker_error)
                self._set_controls()
                return
            self.status.set(label)
            self._overlay_call("status", label)
            if label.casefold() in {"idle", "ready", "done", "stopped", "paused"}:
                self._stop_requested = False
                self._set_controls()
        elif kind == "computer.safety.started":
            self._overlay_call("status", "Verifying")
        elif kind == "task.updated":
            self._update_task(data)
        elif kind in {"task.step", "task.step.updated", "task.step.started", "task.step.finished"}:
            self._record_step(data.get("text", data.get("label", data.get("line", ""))), data.get("task_id"))
        elif kind == "computer.commands":
            for command in data.get("cmds", []):
                if isinstance(command, dict):
                    self._record_step(command.get("line", ""))
                    if command.get("mode", self.mode.get()) == "guide":
                        self._point(command.get("target"), str(command.get("line", "")))
        elif kind == "ink.draw":
            self._overlay_call("draw", data.get("shape", "rect"), data.get("params", {}),
                               color=data.get("color", "#4285ff"), ttl_ms=data.get("ttl_ms", 1200),
                               region=self._frame_region, frame_size=self._frame_size)
        elif kind in {"ink.clear", "computer.ink.clear"}:
            self._overlay_call("clear")
        elif kind in {"guide.point", "computer.point", "point"}:
            self._point(data.get("target", data), str(data.get("label", "")), global_coordinates=data.get("global") is True)
        elif kind == "say":
            text = str(data.get("text", "")).strip()
            if text:
                self._append_text(self.conversation, f"Freefall\n{text}\n\n")
                self._overlay_call("say", text)
                self._record_step(text)
        elif kind in {"input.text.final", "input.text.transcribed", "transcript.final"}:
            text = str(data.get("text", "")).strip()
            if text:
                self._append_text(self.conversation, f"You\n{text}\n\n")
        elif kind == "live.state":
            self.realtime.set(data.get("on") is True)
            detail = str(data.get("error") or ("Continuous conversation is on" if self.realtime.get() else "Continuous conversation is off"))
            self.status.set(detail)
            if data.get("error"):
                self._report_error(detail)
        elif kind in {"clock.sync", "clock.pong", "session.clock"}:
            self._clock = dict(data)
        elif kind == "error":
            text = str(data.get("message", "Something went wrong. Try sending your task again."))
            if self._pending_mode is not None:
                self._pending_mode = None
                self.mode.set(self._accepted_mode)
                self.mode_label.set(self._label(MODES, self._accepted_mode))
                self.live.set(self._accepted_mode == "drive")
                self._drive_consent = False
                self._update_hints()
                self._set_controls()
            self._report_error(text)
        elif kind == "computer.mode.updated" and data.get("mode") in MODES.values():
            self._pending_mode = None
            self.mode.set(data["mode"])
            self.mode_label.set(self._label(MODES, data["mode"]))
            self._accepted_mode = data["mode"]
            if data["mode"] != "drive":
                self._drive_consent = False
            self.live.set(data["mode"] == "drive")
            self._update_hints()
            self._set_controls()

    def _update_task(self, data: dict) -> None:
        task_id = data.get("task_id")
        if not isinstance(task_id, (str, int)) or isinstance(task_id, bool):
            return
        key = str(task_id)
        record = self._tasks.setdefault(key, dict(task_id=task_id, session=self._session_number, steps=[]))
        record["session"] = self._session_number
        record.update({name: data[name] for name in ("title", "state", "notes") if name in data})
        if data.get("state") == "active":
            self._initial_task = ""
        if data.get("state") in {"active", "queued"}:
            record.pop("dismissed", None)
        if self._selected_task is None or data.get("state") == "active":
            self._selected_task = key
        while len(self._tasks) > 100:
            removable = next((k for k, v in self._tasks.items() if k != self._selected_task and v.get("state") not in {"active", "queued"}), None)
            if removable is None:
                break
            del self._tasks[removable]
        self._refresh_tasks()
        self._set_controls()

    def _record_step(self, text, task_id=None) -> None:
        if not isinstance(text, str) or not text.strip():
            return
        key = str(task_id) if task_id is not None else next(
            (key for key, record in self._tasks.items() if record.get("session") == self._session_number and record.get("state") == "active"), None)
        if key in self._tasks:
            steps = self._tasks[key]["steps"]
            if not steps or steps[-1] != text:
                steps.append(text)
                del steps[:-100]
            if self._selected_task == key:
                self._render_steps()

    def _task_action(self, action: str) -> None:
        record = self._tasks.get(self._selected_task or "")
        if (record is None or not self._worker_ready or self._closing or self._disconnecting
                or self._pending_mode is not None):
            return
        if action == "activate" and not self._confirm_drive():
            return
        try:
            self._send(dict(type=f"task.{action}", task_id=record["task_id"]))
            if action == "dismiss":
                record["dismissed"] = True
                self._refresh_tasks()
        except OSError as exc:
            self._report_error(str(exc))

    def _answer_confirmation(self, prompt: dict) -> None:
        if not self._running():
            return
        if self._stop_requested or self._closing or self._disconnecting:
            try:
                self._send(dict(type="confirm", id=prompt.get("id"), approved=False))
            except OSError:
                pass
            return
        self._confirmations.append(prompt)
        self._show_confirmation()

    def _show_confirmation(self) -> None:
        if self._confirmation_dialog is not None or not self._confirmations:
            return
        self._show()
        prompt = self._confirmations.popleft()
        self._confirmation = prompt
        dialog = tk.Toplevel(self.root)
        self._confirmation_dialog = dialog
        dialog.title("Review action · Freefall")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        ttk.Label(dialog, text="Allow this action?", font=("Segoe UI", 14, "bold"), padding=(22, 20, 22, 6)).pack(anchor="w")
        ttk.Label(dialog, text=f"{prompt.get('action', '')}\n\n{prompt.get('reason', '')}", padding=(22, 6, 22, 20), wraplength=530).pack(anchor="w")
        buttons = ttk.Frame(dialog, padding=(20, 0, 20, 20))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Cancel action", command=lambda: self._confirm_answer(False)).pack(side="right")
        ttk.Button(buttons, text="Allow action", command=lambda: self._confirm_answer(True)).pack(side="right", padx=8)
        dialog.protocol("WM_DELETE_WINDOW", lambda: self._confirm_answer(False))
        self._confirmation_timer = self.root.after(59000, lambda: self._confirm_answer(False))
        self._overlay_call("status", "Waiting", "Review the requested action")
        dialog.lift()

    def _confirm_answer(self, approved: bool, *, show_next: bool = True) -> None:
        prompt = self._confirmation
        if prompt is None:
            return
        self._dismiss_confirmation()
        try:
            self._send(dict(type="confirm", id=prompt.get("id"), approved=approved))
        except OSError as exc:
            self._report_error(f"The session ended before your answer was sent: {exc}")
        if show_next:
            self._show_confirmation()

    def _dismiss_confirmation(self) -> None:
        if self._confirmation_timer:
            self.root.after_cancel(self._confirmation_timer)
            self._confirmation_timer = None
        if self._confirmation_dialog:
            self._confirmation_dialog.destroy()
            self._confirmation_dialog = None
        self._confirmation = None

    def _cancel_confirmations(self) -> None:
        self._confirm_answer(False, show_next=False)
        while self._confirmations:
            prompt = self._confirmations.popleft()
            try:
                self._send(dict(type="confirm", id=prompt.get("id"), approved=False))
            except OSError:
                break
        self._confirmations.clear()

    def _start_audio(self) -> None:
        if self._audio_started or not self._worker_ready or not self._ptt_held:
            return
        try:
            self._send({"type": "audio.start"})
        except OSError as exc:
            self._report_error(str(exc))
            self._ptt_held = False
            return
        self._audio_started = True
        self.talk_button.configure(text="Listening… release to send")
        self.status.set("Listening · release to send")
        self._overlay_call("status", "Listening")

    def _ptt_press(self, _event=None) -> str:
        if (self._ptt_held or self._closing or self._disconnecting or self.realtime.get()
                or self._pending_mode is not None):
            return "break"
        if self._task_is_active():
            self.status.set("Pause the current task before starting push to talk.")
            return "break"
        if not self._confirm_drive():
            return "break"
        self._ptt_held = True
        try:
            if not self._running():
                self._begin_session(microphone=True)
            self._start_audio()
        except (OSError, ValueError, RuntimeError) as exc:
            self._ptt_held = False
            self._report_error(str(exc))
        return "break"

    def _ptt_release(self, _event=None) -> str:
        self._ptt_held = False
        if self._audio_started:
            self._audio_started = False
            try:
                self._send({"type": "audio.end"})
                self.status.set("Processing your speech…")
            except OSError as exc:
                self._report_error(str(exc))
        self.talk_button.configure(text="Hold to talk")
        return "break"

    def _focus_out(self, _event=None) -> None:
        def release_if_outside() -> None:
            if not self._destroyed and self.root.focus_displayof() is None:
                self._ptt_release()

        self.root.after_idle(release_if_outside)

    def _unmap(self, event) -> None:
        if event.widget is self.root:
            self._ptt_release()

    def _toggle_realtime(self) -> None:
        if self._closing or self._disconnecting or self._pending_mode is not None:
            return
        desired = self.realtime.get()
        if desired and not self._confirm_drive():
            self.realtime.set(False)
            return
        self._ptt_release()
        try:
            if not self._running():
                if desired:
                    self._begin_session(microphone=True)
            else:
                self._send({"type": "live.start" if desired else "live.stop"})
        except (OSError, ValueError, RuntimeError) as exc:
            self.realtime.set(not desired)
            self._report_error(str(exc))

    def _toggle_speech(self) -> None:
        if self._running() and not (self._closing or self._disconnecting):
            try:
                self._send(dict(type="speech", enabled=self.speech.get()))
            except OSError as exc:
                self.speech.set(not self.speech.get())
                self._report_error(str(exc))

    def _stop(self) -> None:
        if not self._running() or self._stop_requested or self._closing or self._disconnecting:
            return
        self._ptt_release()
        self.realtime.set(False)
        self._stop_requested = True
        self._cancel_confirmations()
        try:
            self._send({"type": "stop"})
        except OSError as exc:
            self._report_error(str(exc))
            self._stop_requested = False
        else:
            if self._worker_error:
                self.status.set(self._worker_error)
                self._overlay_call("status", "Error", self._worker_error)
            else:
                self.status.set("Pausing the task…")
                self._overlay_call("clear")
        self._set_controls()

    def _disconnect(self) -> None:
        if self._running() and not self._disconnecting:
            self._request_shutdown()

    def _request_shutdown(self) -> None:
        self._disconnecting = True
        self._ptt_release()
        self._cancel_confirmations()
        self.realtime.set(False)
        self._drive_consent = False
        try:
            self._send({"type": "shutdown"})
        except OSError as exc:
            self._report_error(str(exc))
            if self.process and self.process.stdin:
                try:
                    self.process.stdin.close()
                except OSError as close_exc:
                    self._report_error(f"Could not close the worker input stream: {close_exc}")
        if not self._worker_error:
            self.status.set("Ending the session…")
        self._set_controls()
        if self._shutdown_timer:
            self.root.after_cancel(self._shutdown_timer)
        self._shutdown_timer = self.root.after(10000, self._shutdown_slow)

    def _shutdown_slow(self) -> None:
        self._shutdown_timer = None
        if self._running():
            self._show()
            self.status.set("Freefall is still finishing. Choose Quit again to close it now.")

    def _close(self) -> None:
        if self._destroyed:
            return
        if not self._running():
            self._destroy()
            return
        if self._closing:
            if messagebox.askokcancel("Close Freefall now?", "The session is still finishing. Close it now?", parent=self.root):
                try:
                    self.process.terminate()
                except OSError as exc:
                    self._report_error(str(exc))
            return
        self._closing = True
        self._request_shutdown()

    def _show(self) -> None:
        self.root.deiconify()
        self.root.lift()

    def _hide(self) -> None:
        self._ptt_release()
        if getattr(self.shell, "available", False):
            self.root.withdraw()
        else:
            self._close()

    def _handle_exit(self, process: subprocess.Popen[str], code: int) -> None:
        if process is not self.process:
            return
        if self._shutdown_timer:
            self.root.after_cancel(self._shutdown_timer)
            self._shutdown_timer = None
        for stream in (process.stdin, process.stdout):
            if stream:
                try:
                    stream.close()
                except OSError as exc:
                    self._report_error(f"Could not close a worker stream: {exc}")
        self.process = None
        self._worker_ready = self._stop_requested = self._disconnecting = False
        self._pending_mode = None
        self._ptt_held = self._audio_started = self._drive_consent = False
        self._session_started = None
        self._frame_region = self._frame_size = None
        self.realtime.set(False)
        self.mode_choice.configure(values=tuple(MODES))
        self.talk_button.configure(text="Hold to talk")
        self._dismiss_confirmation()
        self._confirmations.clear()
        for record in self._tasks.values():
            if record["session"] == self._session_number and record.get("state") in {"active", "queued"}:
                record["state"] = "stopped"
        self.log_line(f"Session closed (exit code {code}).")
        if code != 0 and self._initial_task and not self.task.get("1.0", "end").strip():
            self.task.insert("1.0", self._initial_task)
        self._initial_task = ""
        detail = self._worker_error or f"Session exited with code {code}. Open Activity for details."
        clean_exit = code == 0 and not self._worker_error
        self.status.set("Session ended · send a task to reconnect" if clean_exit else detail)
        if code != 0 and not self._worker_error:
            self._append_text(self.conversation, f"Error\n{detail}\n\n")
        self.session_clock.set("No session")
        self._overlay_call("clear")
        self._overlay_call("status", "Idle" if clean_exit else "Error", "" if clean_exit else detail)
        self._refresh_tasks()
        self._set_controls()
        if self._closing:
            self._destroy()

    def _drain_events(self) -> None:
        self._drain_timer = None
        if self._destroyed:
            return
        for _ in range(200):
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                if kind in {"worker", "line", "exit"}:
                    process, payload = value
                    if process is not self.process:
                        continue
                    if kind == "worker":
                        self._handle_worker_event(payload)
                    elif kind == "line":
                        self.log_line(payload)
                    else:
                        self._handle_exit(process, payload)
                elif kind == "targets":
                    self._apply_targets(value)
                elif kind == "targets_error":
                    self._target_refreshing = False
                    self.refresh_button.configure(state="disabled" if self._running() else "normal")
                    self._report_error(f"Could not refresh apps: {value}")
                elif kind == "shell":
                    if value == "show":
                        self._show()
                    elif value == "stop":
                        self._stop()
                    elif value == "quit":
                        self._close()
                    elif value in {"talk.start", "ptt.start", "audio.start"}:
                        self._ptt_press()
                    elif value in {"talk.end", "ptt.stop", "audio.end"}:
                        self._ptt_release()
                elif kind == "profile-test":
                    token, name, result = value if isinstance(value, tuple) and len(value) == 3 else (None, "", value)
                    if token is not None and token != self._profile_test_token:
                        continue
                    self._profile_test_inflight = None
                    self._update_profile_actions()
                    self.status.set(f"{name}: {result}" if name else result)
                    self.profile_status.set(self.status.get())
                    if result.startswith("Connection failed:"):
                        messagebox.showerror("Model connection", result, parent=self.root)
            except (OSError, ValueError, TypeError, tk.TclError) as exc:
                self.log_line(f"Could not update the session: {exc}")
            if self._destroyed:
                return
        if self._session_started is not None:
            seconds = int(time.monotonic() - self._session_started)
            self.session_clock.set(f"Session {seconds // 60:02d}:{seconds % 60:02d}")
        self._drain_timer = self.root.after(75, self._drain_events)

    def _destroy(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        self._profile_test_token += 1
        self._profile_test_inflight = None
        self._dismiss_confirmation()
        for timer in (self._drain_timer, self._shutdown_timer):
            if timer:
                self.root.after_cancel(timer)
        self._overlay_call("close")
        self.shell.stop()
        self.root.destroy()
