import tkinter as tk
from tkinter import ttk


class LoginView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        title = ttk.Label(self, text="Portfolio Simulator", font=("Segoe UI", 22, "bold"))
        title.pack(pady=(60, 10))

        subtitle = ttk.Label(self, text="Login or create an account to continue.")
        subtitle.pack(pady=(0, 25))

        form = ttk.Frame(self)
        form.pack()

        ttk.Label(form, text="Username").grid(row=0, column=0, sticky="w", pady=6)
        self.username_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.username_var, width=28).grid(row=0, column=1, pady=6)

        ttk.Label(form, text="Password").grid(row=1, column=0, sticky="w", pady=6)
        self.password_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.password_var, show="*", width=28).grid(row=1, column=1, pady=6)

        buttons = ttk.Frame(self)
        buttons.pack(pady=18)

        ttk.Button(buttons, text="Login", command=self._login).grid(row=0, column=0, padx=6)
        ttk.Button(buttons, text="Register", command=self._register).grid(row=0, column=1, padx=6)

        hint = ttk.Label(self, text="Tip: password must be at least 8 characters.", foreground="#555")
        hint.pack(pady=(10, 0))

    def _login(self):
        self.app.do_login(self.username_var.get().strip(), self.password_var.get())

    def _register(self):
        self.app.do_register(self.username_var.get().strip(), self.password_var.get())

    def on_show(self):
        self.password_var.set("")
