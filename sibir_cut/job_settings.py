from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox


def open_job_settings(app):
    old=getattr(app,"_job_settings_window",None)
    if old is not None:
        try:
            if old.winfo_exists():old.lift();return
        except Exception:pass

    w=tk.Toplevel(app);app._job_settings_window=w;w.title("Параметры пера — Sibir Silk");w.geometry("520x470");w.minsize(460,420);w.transient(app)
    body=ttk.Frame(w,padding=16);body.pack(fill="both",expand=True)

    ttk.Label(body,text="Параметры пера",style="Hero.TLabel").pack(anchor="w")
    ttk.Label(body,text="Скорости и высоты для рисования маркером. Offset X/Y и Z первого касания задаются в мастере «Калибровка пера».",style="Muted.TLabel",wraplength=470).pack(anchor="w",pady=(2,12))

    speed=ttk.LabelFrame(body,text="Скорости",padding=10);speed.pack(fill="x",pady=(0,10))
    for lab,var in [("Скорость рисования, мм/с",app.work_speed),("Холостой ход, мм/с",app.travel_speed)]:
        row=ttk.Frame(speed);row.pack(fill="x",pady=3);ttk.Label(row,text=lab).pack(side="left");ttk.Entry(row,textvariable=var,width=16).pack(side="right")

    z=ttk.LabelFrame(body,text="Высоты",padding=10);z.pack(fill="x",pady=(0,10))
    for lab,var in [
        ("Прижим пера ниже Z касания, мм (0…0,5)",app.pen_press),
        ("Подъём пера над Z касания, мм (≥ 3)",app.pen_lift),
        ("Минимальная безопасная Z, мм",app.safe_z),
    ]:
        row=ttk.Frame(z);row.pack(fill="x",pady=3);ttk.Label(row,text=lab).pack(side="left");ttk.Entry(row,textvariable=var,width=16).pack(side="right")
    ttk.Label(z,text="Рабочая Z = Z касания − прижим. Перо поднимается не ниже Z касания + подъём и не ниже минимальной безопасной Z.",style="Muted.TLabel",wraplength=450).pack(anchor="w",pady=(6,0))

    bar=ttk.Frame(body);bar.pack(fill="x",pady=(4,12))
    def apply():
        try:
            app.apply_job_settings()
            if hasattr(app,"update_main_summary"):app.update_main_summary()
        except Exception as exc:messagebox.showerror("Параметры пера",str(exc),parent=w)
    ttk.Button(bar,text="Применить",style="Accent.TButton",command=apply).pack(side="right")
    ttk.Button(bar,text="Закрыть",command=w.destroy).pack(side="right",padx=6)

    def closed():app._job_settings_window=None;w.destroy()
    w.protocol("WM_DELETE_WINDOW",closed)
