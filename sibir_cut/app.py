from __future__ import annotations
import json, math, copy, threading, queue, time, tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from pathlib import Path
from .models import Project, SceneObject
from .pipeline import import_paths, prepare_paths, detect_import_kind
from .geometry import bbox, path_length, transformed_paths, object_world_center, set_object_transform_about_center
from .gcode import generate_gcode, GCodeError, analyze_path_bounds
from .pack3mf import build_orca_preview_3mf
from .projectio import save_project, load_project
from .lan_gui import upload_path_via_lan
from .printer_manager import open_printer_manager, auto_connect_saved_printer
from .calibration_wizard import open_calibration_wizard
from .job_settings import open_job_settings
from .modern_ui import RoundedButton, RoundedPanel
from .board_ui import BoardController
from . import __version__

APP_TITLE=f'Sibir Silk {__version__}'

class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title(APP_TITLE); self.geometry('1460x900'); self.minsize(1120,700);self.configure(bg='#eef2f5')
        self.project=Project();self.current_file=None;self.zoom=2.2;self.origin=(28,28);self.history=[];self.future=[]
        self.prepared_paths=[];self.prepare_error=None;self._busy=False;self._busy_win=None
        self._drag=None;self._drag_active=False;self._transform_handle_radius=12;self.last_export_path=None
        self._lan_window=None;self._lan_client=None;self._printer_manager_window=None;self._calibration_wizard_window=None;self._job_settings_window=None
        self._printer_status_kind='idle';self._printer_status_value='Принтер не подключен'
        self.board_ui=BoardController(self)
        self._style();self._build();self.refresh_all();self.protocol('WM_DELETE_WINDOW',self._close_app)
        self.after(450,lambda:auto_connect_saved_printer(self));self.after(1200,self._poll_printer_status)
    def _style(self):
        s=ttk.Style(self)
        try:s.theme_use('clam')
        except:pass
        s.configure('.',font=('Segoe UI',10))
        s.configure('TButton',padding=(10,7),font=('Segoe UI',10))
        s.configure('Accent.TButton',padding=(11,8),font=('Segoe UI',10,'bold'),foreground='white',background='#0f766e')
        s.map('Accent.TButton',background=[('active','#115e59'),('pressed','#134e4a')])
        s.configure('Danger.TButton',padding=(11,8),font=('Segoe UI',10,'bold'),foreground='white',background='#dc2626')
        s.configure('Title.TLabel',font=('Segoe UI',12,'bold'))
        s.configure('Hero.TLabel',font=('Segoe UI',20,'bold'),foreground='#0f172a')
        s.configure('Step.TLabel',font=('Segoe UI',16,'bold'),foreground='#0f172a')
        s.configure('Muted.TLabel',font=('Segoe UI',10),foreground='#64748b')
        s.configure('Card.TFrame',background='#ffffff')
        s.configure('Card.TLabel',background='#ffffff',foreground='#0f172a')
        s.configure('TLabelframe',padding=6)
        s.configure('TLabelframe.Label',font=('Segoe UI',10,'bold'))

    def _build(self):
        # ----- header -------------------------------------------------------
        header=tk.Frame(self,bg='#ffffff',height=72,highlightthickness=0);header.pack(fill='x');header.pack_propagate(False)
        brand=tk.Frame(header,bg='#ffffff');brand.pack(side='left',padx=(18,20),pady=10)
        mark=tk.Canvas(brand,width=42,height=42,bg='#ffffff',highlightthickness=0)
        mark.pack(side='left')
        mark.create_oval(3,3,39,39,fill='#0f766e',outline='')
        mark.create_line(12,28,19,15,27,28,33,14,fill='white',width=4,smooth=True)
        mark.create_polygon(28,28,36,30,31,22,fill='#f97316',outline='')
        tk.Label(brand,text='SIBIR SILK',bg='#ffffff',fg='#0f172a',font=('Segoe UI',17,'bold')).pack(side='left',padx=(9,0))
        tk.Label(brand,text='PCB silkscreen • Bambu A1',bg='#ffffff',fg='#64748b',font=('Segoe UI',9)).pack(side='left',padx=(8,0),pady=(6,0))

        tools=tk.Frame(header,bg='#ffffff');tools.pack(side='left',fill='y',pady=13)
        for text,cmd in [('Импорт',self.do_import),('Открыть',self.open_project),('Сохранить',self.save_project),('↶',self.undo),('↷',self.redo)]:
            b=tk.Button(tools,text=text,command=cmd,relief='flat',bd=0,bg='#f8fafc',fg='#334155',activebackground='#e2e8f0',font=('Segoe UI',10,'bold' if text in ('Импорт','Открыть','Сохранить') else 'normal'),padx=12,pady=7,cursor='hand2')
            b.pack(side='left',padx=3)

        hright=tk.Frame(header,bg='#ffffff');hright.pack(side='right',padx=18,pady=12)
        self.printer_chip=RoundedButton(hright,'Принтер не подключен',lambda:open_printer_manager(self),width=250,height=42,radius=14,bg='#e2e8f0',fg='#475569',hover='#cbd5e1',parent_bg='#ffffff',font=('Segoe UI',9,'bold'))
        self.printer_chip.pack(side='right',padx=(8,0))
        RoundedButton(hright,'Калибровка',lambda:open_calibration_wizard(self),width=125,height=42,radius=14,bg='#0f172a',fg='white',hover='#1e293b',parent_bg='#ffffff').pack(side='right')

        # ----- main work area ----------------------------------------------
        work=tk.Frame(self,bg='#eef2f5');work.pack(fill='both',expand=True,padx=14,pady=14)

        left=RoundedPanel(work,width=255,radius=18,fill='#ffffff',outline='#dde3e9',pad=14,parent_bg='#eef2f5')
        left.pack(side='left',fill='y');left.pack_propagate(False)
        li=left.inner
        tk.Label(li,text='Объекты',bg='#ffffff',fg='#0f172a',font=('Segoe UI',13,'bold')).pack(anchor='w')
        tk.Label(li,text='SVG-контуры или плата из Gerber (ZIP)',bg='#ffffff',fg='#94a3b8',font=('Segoe UI',9)).pack(anchor='w',pady=(0,8))
        self.listbox=tk.Listbox(li,exportselection=False,relief='flat',bd=0,highlightthickness=1,highlightbackground='#e2e8f0',bg='#ffffff',fg='#0f172a',selectbackground='#ccfbf1',selectforeground='#134e4a',font=('Segoe UI',10))
        self.listbox.pack(fill='both',expand=True,pady=(0,12));self.listbox.bind('<<ListboxSelect>>',lambda e:self.load_obj_fields())

        tk.Label(li,text='Положение',bg='#ffffff',fg='#0f172a',font=('Segoe UI',11,'bold')).pack(anchor='w',pady=(2,6))
        self.vars={k:tk.DoubleVar() for k in ('x','y','scale','rotation')};self.vars['scale'].set(1)
        grid=tk.Frame(li,bg='#ffffff');grid.pack(fill='x')
        for row,(k,label) in enumerate([('x','X, мм'),('y','Y, мм'),('scale','Масштаб'),('rotation','Поворот, °')]):
            tk.Label(grid,text=label,bg='#ffffff',fg='#475569',font=('Segoe UI',9)).grid(row=row,column=0,sticky='w',pady=3)
            ttk.Entry(grid,textvariable=self.vars[k],width=12).grid(row=row,column=1,sticky='e',pady=3)
        grid.columnconfigure(0,weight=1)
        ttk.Button(li,text='Применить',command=self.apply_transform).pack(fill='x',pady=(7,4))
        row=tk.Frame(li,bg='#ffffff');row.pack(fill='x')
        ttk.Button(row,text='Зеркало X',command=lambda:self.mirror('x')).pack(side='left',expand=True,fill='x',padx=(0,2))
        ttk.Button(row,text='Зеркало Y',command=lambda:self.mirror('y')).pack(side='left',expand=True,fill='x',padx=(2,0))
        row2=tk.Frame(li,bg='#ffffff');row2.pack(fill='x',pady=(4,0))
        ttk.Button(row2,text='По центру',command=lambda:self.align('center')).pack(side='left',expand=True,fill='x',padx=(0,2))
        ttk.Button(row2,text='К левому',command=lambda:self.align('left')).pack(side='left',expand=True,fill='x',padx=(2,0))
        row3=tk.Frame(li,bg='#ffffff');row3.pack(fill='x',pady=(4,0))
        ttk.Button(row3,text='Дублировать…',command=self.duplicate_many).pack(side='left',expand=True,fill='x',padx=(0,2))
        ttk.Button(row3,text='Удалить',command=self.delete).pack(side='left',expand=True,fill='x',padx=(2,0))

        center=tk.Frame(work,bg='#eef2f5');center.pack(side='left',fill='both',expand=True,padx=14)
        canvas_shell=tk.Frame(center,bg='#ffffff',highlightthickness=1,highlightbackground='#dbe3ea')
        canvas_shell.pack(fill='both',expand=True)
        canvas_top=tk.Frame(canvas_shell,bg='#ffffff',height=44);canvas_top.pack(fill='x');canvas_top.pack_propagate(False)
        tk.Label(canvas_top,text='Рабочий стол A1  •  256 × 256 мм',bg='#ffffff',fg='#334155',font=('Segoe UI',10,'bold')).pack(side='left',padx=(12,8))
        tk.Label(canvas_top,text='перетащить • ○ повернуть • ■ размер',bg='#ffffff',fg='#94a3b8',font=('Segoe UI',9)).pack(side='left')
        ttk.Button(canvas_top,text='−',width=3,command=lambda:self.set_zoom(self.zoom/1.2)).pack(side='right',padx=(2,8),pady=7)
        ttk.Button(canvas_top,text='+',width=3,command=lambda:self.set_zoom(self.zoom*1.2)).pack(side='right',pady=7)
        self.canvas=tk.Canvas(canvas_shell,bg='#f7f9fb',highlightthickness=0)
        self.canvas.pack(fill='both',expand=True,padx=1,pady=(0,1));self.canvas.bind('<Configure>',lambda e:self.draw());self.canvas.bind('<MouseWheel>',self.on_wheel);self.canvas.bind('<Button-1>',self.on_canvas_press);self.canvas.bind('<B1-Motion>',self.on_canvas_drag);self.canvas.bind('<ButtonRelease-1>',self.on_canvas_release);self.canvas.bind('<Motion>',self.on_canvas_hover)

        right=RoundedPanel(work,width=330,radius=18,fill='#ffffff',outline='#dde3e9',pad=16,parent_bg='#eef2f5')
        right.pack(side='right',fill='y');right.pack_propagate(False)
        ri=right.inner
        tk.Label(ri,text='Задание',bg='#ffffff',fg='#0f172a',font=('Segoe UI',13,'bold')).pack(anchor='w')
        self.task_desc=tk.Label(ri,text='Рисование маркером по контурам. Параметры пера — в настройках.',bg='#ffffff',fg='#64748b',font=('Segoe UI',9),wraplength=280,justify='left');self.task_desc.pack(anchor='w',pady=(2,4))

        self.work_speed=tk.DoubleVar();self.travel_speed=tk.DoubleVar();self.safe_z=tk.DoubleVar();self.pen_press=tk.DoubleVar();self.pen_lift=tk.DoubleVar()

        self.main_summary=tk.Label(ri,text='',bg='#ffffff',fg='#475569',font=('Segoe UI',9),justify='left',anchor='w',wraplength=285)
        self.main_summary.pack(fill='x',pady=(4,6))
        ttk.Button(ri,text='⚙  Параметры пера',command=lambda:open_job_settings(self)).pack(fill='x',pady=(0,10))
        self.calib_label=tk.Label(ri,text='',bg='#ffffff',fg='#b91c1c',font=('Segoe UI',9,'bold'),justify='left',anchor='w',wraplength=285)
        self.calib_label.pack(fill='x',pady=(2,8))
        ttk.Button(ri,text='Калибровка пера',command=lambda:open_calibration_wizard(self)).pack(fill='x',pady=(0,10))

        sep=tk.Frame(ri,bg='#e2e8f0',height=1);sep.pack(fill='x',pady=(0,10))
        self.job_area=tk.Frame(ri,bg='#ffffff');self.job_area.pack(fill='x')
        self.svg_job_frame=tk.Frame(self.job_area,bg='#ffffff')
        self.slice_btn=RoundedButton(self.svg_job_frame,'СОЗДАТЬ G-CODE',self.export,width=285,height=48,radius=15,bg='#0f172a',fg='white',hover='#1e293b',parent_bg='#ffffff',font=('Segoe UI',11,'bold'))
        self.slice_btn.pack(fill='x',pady=(0,8))
        self.send_btn=RoundedButton(self.svg_job_frame,'СОЗДАТЬ И ОТПРАВИТЬ',self.export_and_send,width=285,height=52,radius=15,bg='#f97316',fg='white',hover='#ea580c',parent_bg='#ffffff',font=('Segoe UI',11,'bold'))
        self.send_btn.pack(fill='x')
        ttk.Button(self.svg_job_frame,text='Анимация траектории',command=self.animate_preview).pack(fill='x',pady=(14,0))
        self.svg_job_frame.pack(fill='x')
        self.board_frame=self.board_ui.build_panel(self.job_area)
        self._mode_board=False
        ttk.Button(ri,text='Профиль принтера / G-code',command=self.printer_profile).pack(fill='x',pady=(10,0))

        bottom=tk.Frame(self,bg='#ffffff',height=34);bottom.pack(fill='x');bottom.pack_propagate(False)
        self.status=tk.Label(bottom,text='',bg='#ffffff',fg='#475569',font=('Segoe UI',9));self.status.pack(side='left',padx=14)
        self.warn=tk.Label(bottom,text='',bg='#ffffff',fg='#b45309',font=('Segoe UI',9,'bold'));self.warn.pack(side='right',padx=14)

    def set_printer_status(self,text,kind='idle'):
        self._printer_status_value=str(text);self._printer_status_kind=str(kind)
        colors={
            'ok':('#dcfce7','#166534','#bbf7d0'),
            'warn':('#fef3c7','#92400e','#fde68a'),
            'bad':('#fee2e2','#991b1b','#fecaca'),
            'idle':('#e2e8f0','#475569','#cbd5e1'),
        }
        bg,fg,hover=colors.get(kind,colors['idle'])
        if hasattr(self,'printer_chip'):
            label=str(text)
            if len(label)>35:label=label[:32]+'…'
            self.printer_chip.config(text=label,bg=bg,fg=fg,hover=hover)

    def _poll_printer_status(self):
        c=getattr(self,'_lan_client',None)
        if c is not None:
            try:
                if c.connected:
                    st=c.status_summary();state=str(st.get('gcode_state') or '—')
                    self.set_printer_status(f'A1 • {c.host} • {state}','ok')
                elif self._printer_status_kind=='ok':
                    self.set_printer_status(f'A1 • {c.host} • нет связи','bad')
            except Exception:pass
        try:self.after(1500,self._poll_printer_status)
        except Exception:pass

    def update_main_summary(self):
        if not hasattr(self,'main_summary'):return
        m=self.project.pen
        self.main_summary.config(text=f'{m.name}\nСкорость {m.work_speed:.0f} мм/с • холостой ход {m.travel_speed:.0f} мм/с\nПрижим {m.drawing_press_depth:.2f} мм • подъём {m.drawing_lift_height:.1f} мм')

    def _close_app(self):
        c=getattr(self,'_lan_client',None)
        if c is not None:
            try:c.close()
            except Exception:pass
        self.destroy()

    def _update_mode(self):
        board=self.board_ui.active
        if board!=self._mode_board:
            self._mode_board=board
            if board:
                self.svg_job_frame.pack_forget();self.board_frame.pack(fill='x')
                self.task_desc.config(text='Шелкография платы из Gerber: метки на бумаге, затем плата.')
            else:
                self.board_frame.pack_forget();self.svg_job_frame.pack(fill='x')
                self.task_desc.config(text='Рисование маркером по контурам. Параметры пера — в настройках.')
        if board:self.board_ui.update_panel()
    def current_index(self):
        s=self.listbox.curselection();return s[0] if s else None
    def load_obj_fields(self):
        if self.board_ui.active:
            b=self.project.board
            if b.x is not None:self.vars['x'].set(b.x);self.vars['y'].set(b.y)
            self.vars['scale'].set(1);self.vars['rotation'].set(0)
            try:self.draw()
            except Exception:pass
            return
        i=self.current_index();
        if i is None:return
        o=self.project.objects[i]
        for k in ('x','y','scale','rotation'):self.vars[k].set(getattr(o,'rotation_deg' if k=='rotation' else k))
        try:self.draw()
        except Exception:pass
    def checkpoint(self):
        self.history.append(copy.deepcopy(self.project));self.history=self.history[-50:];self.future.clear()
    def undo(self):
        if not self.history:return
        self.future.append(copy.deepcopy(self.project));self.project=self.history.pop();self.refresh_all()
    def redo(self):
        if not self.future:return
        self.history.append(copy.deepcopy(self.project));self.project=self.future.pop();self.refresh_all()
    def apply_transform(self):
        if self.board_ui.active:
            if self.board_ui.set_position(self.vars['x'].get(),self.vars['y'].get()):self.refresh_all()
            else:self.load_obj_fields()
            return
        i=self.current_index();
        if i is None:return
        self.checkpoint();o=self.project.objects[i];o.x=self.vars['x'].get();o.y=self.vars['y'].get();o.scale=max(0.001,self.vars['scale'].get());o.rotation_deg=self.vars['rotation'].get();self.refresh_all()
    def mirror(self,ax):
        if self.board_ui.active:
            messagebox.showinfo('Плата','Для платы зеркало не нужно: выберите сторону справа. Низ рисуется зеркально, как вид снизу.',parent=self);return
        i=self.current_index();
        if i is None:return
        self.checkpoint();o=self.project.objects[i];setattr(o,'mirror_'+ax,not getattr(o,'mirror_'+ax));self.refresh_all()
    def duplicate_many(self):
        if self.board_ui.active:return
        i=self.current_index()
        if i is None:return
        n=simpledialog.askinteger('Дублирование','Сколько копий создать?',initialvalue=2,minvalue=1,maxvalue=100,parent=self)
        if not n:return
        self.checkpoint();base=self.project.objects[i]
        for k in range(n):
            d=SceneObject.from_dict(base.to_dict());d.name=f'{base.name} копия {k+1}';d.x+=(k+1)*5;d.y+=(k+1)*5;self.project.objects.append(d)
        self.refresh_all()
    def align(self,mode):
        if self.board_ui.active:
            (self.board_ui.center if mode=='center' else self.board_ui.to_left)();return
        i=self.current_index()
        if i is None:return
        self.checkpoint();o=self.project.objects[i]
        from .geometry import transformed_paths
        ps=transformed_paths(o);x0,y0,x1,y1=bbox(ps);p=self.project.printer
        l,b,r,t=p.safe_bounds
        if mode=='center':o.x+=(l+r)/2-(x0+x1)/2;o.y+=(b+t)/2-(y0+y1)/2
        elif mode=='left':o.x+=l-x0
        self.refresh_all()

    def delete(self):
        if self.board_ui.active:self.board_ui.close();return
        i=self.current_index();
        if i is not None:self.checkpoint();self.project.objects.pop(i);self.refresh_all()
    def _run_background(self, title, fn, on_success):
        if self._busy:
            messagebox.showinfo('Sibir Silk','Сейчас уже выполняется обработка. Дождитесь её завершения.',parent=self)
            return
        self._busy=True
        w=tk.Toplevel(self);self._busy_win=w;w.title(title);w.geometry('430x130');w.transient(self);w.resizable(False,False)
        ttk.Label(w,text=title,style='Title.TLabel').pack(anchor='w',padx=16,pady=(16,6))
        ttk.Label(w,text='Окно можно перемещать — интерфейс не должен зависать.').pack(anchor='w',padx=16)
        bar=ttk.Progressbar(w,mode='indeterminate');bar.pack(fill='x',padx=16,pady=14);bar.start(12)
        w.protocol('WM_DELETE_WINDOW',lambda:None)

        results=queue.Queue(maxsize=1);started=time.monotonic();timed_out={'value':False}
        def worker():
            try:results.put((fn(),None))
            except Exception as exc:results.put((None,exc))
        def poll():
            try:result,error=results.get_nowait()
            except queue.Empty:
                elapsed=time.monotonic()-started
                if elapsed>45:
                    timed_out['value']=True;self._busy=False;self._busy_win=None
                    try:bar.stop();w.destroy()
                    except Exception:pass
                    messagebox.showerror(title,'Обработка превысила 45 секунд и остановлена для интерфейса. Закройте приложение и пришлите проблемный файл — такая операция не должна длиться так долго.',parent=self)
                    return
                self.after(50,poll);return
            self._busy=False;self._busy_win=None
            try:bar.stop();w.destroy()
            except Exception:pass
            if error is not None:
                messagebox.showerror(title,str(error),parent=self)
                return
            try:on_success(result)
            except Exception as exc:
                messagebox.showerror(title,str(exc),parent=self)
        threading.Thread(target=worker,daemon=True).start()
        self.after(50,poll)

    def do_import(self):
        f=filedialog.askopenfilename(filetypes=[('SVG или Gerber (ZIP)','*.svg *.zip'),('SVG','*.svg'),('Gerber (ZIP)','*.zip'),('Все файлы','*.*')])
        if not f:return
        if Path(f).suffix.lower()=='.zip':
            self.board_ui.open_archive(f);return
        if self.board_ui.active:
            if not messagebox.askyesno('Импорт','Открыта плата. Закрыть её и импортировать SVG?',parent=self):return
            self.board_ui.close(ask=False)
        try:
            detect_import_kind(f)
        except Exception as exc:
            messagebox.showerror('Импорт',str(exc),parent=self);return

        def imported(paths):
            if not paths:
                raise ValueError('Контуры не найдены')
            self.checkpoint();x0,y0,x1,y1=bbox(paths)
            l,b,r,t=self.project.printer.safe_bounds;ww=max(0.001,x1-x0);hh=max(0.001,y1-y0)
            fit=max(0.001,min(1.0,(r-l-10.0)/ww,(t-b-10.0)/hh))
            o=SceneObject(Path(f).name,paths,x=(l+5)-x0*fit,y=(b+5)-y0*fit,scale=fit,source=f)
            self.project.objects.append(o)
            def prepared(paths2):
                self.prepared_paths=paths2;self.prepare_error=None
                self.listbox.delete(0,'end');[self.listbox.insert('end',obj.name) for obj in self.project.objects]
                self.refresh_fields();self.draw();self.update_status()
            self._run_background('Подготовка траектории…',lambda:prepare_paths(self.project.objects),prepared)

        self._run_background('Чтение SVG…',lambda:import_paths(f),imported)
    def apply_job_settings(self):
        try:
            self.sync_pen();self.apply_active_tool_calibration();self.refresh_all()
        except Exception as exc:
            messagebox.showerror('Параметры',str(exc),parent=self)
    def sync_pen(self):
        m=self.project.pen
        m.work_speed=max(0.1,self.work_speed.get());m.travel_speed=max(0.1,self.travel_speed.get());m.safe_z=self.safe_z.get()
        m.drawing_press_depth=max(0.0,self.pen_press.get());m.drawing_lift_height=max(0.0,self.pen_lift.get())
    def apply_active_tool_calibration(self):
        p=self.project.printer;m=self.project.pen
        cur=p.apply_tool_calibration()
        if cur.get('calibrated'):
            m.safe_z=max(float(m.safe_z),float(cur['safe_z']))
        return cur
    def refresh_fields(self):
        m=self.project.pen
        self.work_speed.set(m.work_speed);self.travel_speed.set(m.travel_speed);self.safe_z.set(m.safe_z);self.pen_press.set(m.drawing_press_depth);self.pen_lift.set(m.drawing_lift_height)
        p=self.project.printer
        if p.calibrated:
            self.calib_label.config(text=f'✓ ПЕРО: Offset X={p.tool_offset_x:.2f}, Y={p.tool_offset_y:.2f}, Z={p.work_z:.3f}',foreground='#15803d')
        else:
            self.calib_label.config(text='⚠ ПЕРО: калибровка не завершена',foreground='#b91c1c')
        self.update_main_summary()
    def _rebuild_prepared(self):
        try:
            self.prepared_paths=prepare_paths(self.project.objects);self.prepare_error=None
        except Exception as exc:
            self.prepared_paths=[];self.prepare_error=str(exc)
    def refresh_all(self):
        self.apply_active_tool_calibration()
        sel=self.current_index();self._rebuild_prepared();self.listbox.delete(0,'end')
        self.board_ui.sync();self._update_mode()
        if self.board_ui.active:
            self.listbox.insert('end',self.board_ui.list_label());self.listbox.selection_set(0);self.listbox.activate(0)
            b=self.project.board
            if b.x is not None:self.vars['x'].set(b.x);self.vars['y'].set(b.y)
            self.vars['scale'].set(1);self.vars['rotation'].set(0)
        else:
            [self.listbox.insert('end',o.name) for o in self.project.objects]
            if sel is not None and sel<len(self.project.objects):self.listbox.selection_set(sel);self.listbox.activate(sel)
        self.refresh_fields();self.draw();self.update_status()
    def _canvas_to_bed(self,cx,cy):
        ox,oy=self.origin;z=self.zoom;p=self.project.printer
        return ((cx-ox)/z, p.bed_height-(cy-oy)/z)
    def _bed_to_canvas(self,x,y):
        ox,oy=self.origin;z=self.zoom;p=self.project.printer
        return (ox+x*z,oy+(p.bed_height-y)*z)
    def _object_bounds(self,obj):
        try:return bbox(transformed_paths(obj))
        except Exception:return (0,0,0,0)
    def _sync_transform_fields(self,obj):
        self.vars['x'].set(round(float(obj.x),3));self.vars['y'].set(round(float(obj.y),3))
        self.vars['scale'].set(round(float(obj.scale),4));self.vars['rotation'].set(round(float(obj.rotation_deg),2))
    def _transform_handles(self,index=None):
        if index is None:index=self.current_index()
        if index is None or index<0 or index>=len(self.project.objects):return None
        obj=self.project.objects[index];x0,y0,x1,y1=self._object_bounds(obj)
        A=self._bed_to_canvas(x0,y1);B=self._bed_to_canvas(x1,y0)
        mx=(A[0]+B[0])/2.0
        return {
            'bounds':(A[0],A[1],B[0],B[1]),
            'rotate':(mx,A[1]-28.0),
            'rotate_anchor':(mx,A[1]),
            'scale':(B[0],B[1]),
        }
    def _near_px(self,event,point,radius=None):
        if point is None:return False
        r=float(radius or self._transform_handle_radius)
        return math.hypot(float(event.x)-point[0],float(event.y)-point[1])<=r
    def _point_inside_selected_box(self,event):
        h=self._transform_handles()
        if not h:return False
        x0,y0,x1,y1=h['bounds'];pad=3
        return min(x0,x1)-pad<=event.x<=max(x0,x1)+pad and min(y0,y1)-pad<=event.y<=max(y0,y1)+pad
    def _clamp_object_to_work_area(self,obj):
        x0,y0,x1,y1=self._object_bounds(obj);p=self.project.printer;l,b,r,t=p.safe_bounds
        xl=max(l,float(p.tool_offset_x));xr=min(r,float(p.bed_width)+float(p.tool_offset_x))
        yb=max(b,float(p.tool_offset_y));yt=min(t,float(p.bed_height)+float(p.tool_offset_y))
        if x0<xl:obj.x+=xl-x0
        if x1>xr:obj.x-=x1-xr
        if y0<yb:obj.y+=yb-y0
        if y1>yt:obj.y-=y1-yt
    def on_canvas_press(self,event):
        if self.board_ui.active:return self.board_ui.on_press(event)
        x,y=self._canvas_to_bed(event.x,event.y)
        sel=self.current_index();handles=self._transform_handles(sel)
        action=None;hit=sel
        if handles and self._near_px(event,handles['rotate'],14):
            action='rotate'
        elif handles and self._near_px(event,handles['scale'],14):
            action='scale'
        else:
            hit=None
            for i in range(len(self.project.objects)-1,-1,-1):
                x0,y0,x1,y1=self._object_bounds(self.project.objects[i])
                if x0-2<=x<=x1+2 and y0-2<=y<=y1+2:
                    hit=i;break
            if hit is not None:action='move'
        if hit is None:
            self.listbox.selection_clear(0,'end');self._drag=None;self._drag_active=False;self.draw();return
        self.listbox.selection_clear(0,'end');self.listbox.selection_set(hit);self.listbox.activate(hit);self.load_obj_fields()
        self.checkpoint();o=self.project.objects[hit];center=object_world_center(o)
        drag={
            'index':hit,'action':action,'start_pointer':(x,y),'start_xy':(float(o.x),float(o.y)),
            'start_scale':float(o.scale),'start_rotation':float(o.rotation_deg),'center':center,
        }
        if action=='rotate':
            drag['start_angle']=math.atan2(y-center[1],x-center[0])
        elif action=='scale':
            drag['start_distance']=max(1e-6,math.hypot(x-center[0],y-center[1]))
        self._drag=drag;self._drag_active=True
    def on_canvas_drag(self,event):
        if self.board_ui.active:return self.board_ui.on_drag(event)
        if not self._drag:return
        i=self._drag['index']
        if i>=len(self.project.objects):return
        x,y=self._canvas_to_bed(event.x,event.y);o=self.project.objects[i];action=self._drag.get('action','move')
        if action=='move':
            sx,sy=self._drag['start_pointer'];ox0,oy0=self._drag['start_xy']
            o.x=ox0+(x-sx);o.y=oy0+(y-sy);self._clamp_object_to_work_area(o)
        elif action=='rotate':
            cx,cy=self._drag['center'];ang=math.atan2(y-cy,x-cx)
            deg=self._drag['start_rotation']+math.degrees(ang-self._drag['start_angle'])
            # Holding Shift snaps to 15 degrees; otherwise rotation is continuous.
            if int(getattr(event,'state',0)) & 0x0001:deg=round(deg/15.0)*15.0
            deg=((deg+180.0)%360.0)-180.0
            set_object_transform_about_center(o,self._drag['center'],scale=self._drag['start_scale'],rotation_deg=deg)
        elif action=='scale':
            cx,cy=self._drag['center'];dist=max(1e-6,math.hypot(x-cx,y-cy));ratio=dist/self._drag['start_distance']
            new_scale=max(0.01,min(100.0,self._drag['start_scale']*ratio))
            set_object_transform_about_center(o,self._drag['center'],scale=new_scale,rotation_deg=self._drag['start_rotation'])
        self._sync_transform_fields(o);self.draw()
    def on_canvas_release(self,event):
        if self.board_ui.active:return self.board_ui.on_release(event)
        if not self._drag:return
        self._drag=None;self._drag_active=False;self.refresh_all()
    def on_canvas_hover(self,event):
        if self.board_ui.active:
            try:self.canvas.configure(cursor=self.board_ui.cursor(event))
            except Exception:pass
            return
        try:
            h=self._transform_handles()
            if h and self._near_px(event,h['rotate'],14):cursor='crosshair'
            elif h and self._near_px(event,h['scale'],14):cursor='sizing'
            elif h and self._point_inside_selected_box(event):cursor='fleur'
            else:cursor=''
            self.canvas.configure(cursor=cursor)
        except Exception:
            try:self.canvas.configure(cursor='')
            except Exception:pass
    def set_zoom(self,z):self.zoom=max(0.4,min(8,z));self.draw()
    def on_wheel(self,e):self.set_zoom(self.zoom*(1.12 if e.delta>0 else 1/1.12))
    def draw(self):
        c=self.canvas;c.delete('all');ox,oy=self.origin;z=self.zoom;p=self.project.printer
        def pt(x,y):return ox+x*z, oy+(p.bed_height-y)*z
        x0,y0=pt(0,p.bed_height);x1,y1=pt(p.bed_width,0);c.create_rectangle(x0,y0,x1,y1,fill='white',outline='#64748b',width=2)
        for x in range(0,257,10):
            a=pt(x,0);b=pt(x,p.bed_height);c.create_line(*a,*b,fill='#e2e8f0')
        for y in range(0,257,10):
            a=pt(0,y);b=pt(p.bed_width,y);c.create_line(*a,*b,fill='#e2e8f0')
        l,bm,r,t=p.safe_bounds
        A=pt(0,p.bed_height);B=pt(p.bed_width,t);c.create_rectangle(A[0],A[1],B[0],B[1],fill='#e5e7eb',outline='')
        A=pt(0,bm);B=pt(p.bed_width,0);c.create_rectangle(A[0],A[1],B[0],B[1],fill='#e5e7eb',outline='')
        A=pt(0,t);B=pt(l,bm);c.create_rectangle(A[0],A[1],B[0],B[1],fill='#e5e7eb',outline='')
        A=pt(r,t);B=pt(p.bed_width,bm);c.create_rectangle(A[0],A[1],B[0],B[1],fill='#e5e7eb',outline='')
        a=pt(l,bm);bb=pt(r,t);c.create_rectangle(a[0],bb[1],bb[0],a[1],outline='#64748b',dash=(5,4),width=2)
        if self.board_ui.active:
            self.board_ui.draw(c,pt,z)
            c.create_text(ox+8,oy+8,text=self.board_ui.help_text(),anchor='nw',fill='#334155')
            try:hgt=int(c.winfo_height());wid=int(c.winfo_width())
            except Exception:hgt=wid=0
            if hgt>100:c.create_text(8,hgt-8,text=self.board_ui.steps_text(),anchor='sw',fill='#475569',font=('Segoe UI',9),width=max(200,wid-16))
            return
        if self._drag_active:
            paths=[]
            for obj in self.project.objects:paths.extend(transformed_paths(obj))
        else:
            paths=self.prepared_paths
        prev=None
        for idx,path in enumerate(paths,1):
            if not path:continue
            if prev is not None:
                a=pt(*prev);bq=pt(*path[0]);c.create_line(*a,*bq,fill='#2563eb',dash=(4,3),width=1)
            xy=[];step=max(1,len(path)//1200);sample=path[::step]
            if path and sample[-1]!=path[-1]:sample=sample+[path[-1]]
            for x,y in sample:xy+=pt(x,y)
            if len(xy)>=4:c.create_line(*xy,fill='#dc2626',width=2)
            if len(path)>=2 and idx<=300:
                q0=pt(*path[0]);q1=pt(*path[min(1,len(path)-1)]);c.create_line(*q0,*q1,fill='#dc2626',width=2,arrow='last')
                c.create_text(q0[0]+5,q0[1]-5,text=str(idx),anchor='sw',fill='#7f1d1d')
            prev=path[-1]
        sel=self.current_index()
        if sel is not None and sel<len(self.project.objects):
            h=self._transform_handles(sel)
            if h:
                xa,ya,xb,yb=h['bounds'];rx,ry=h['rotate'];rax,ray=h['rotate_anchor'];sx,sy=h['scale']
                c.create_rectangle(xa,ya,xb,yb,outline='#0f766e',dash=(6,3),width=2)
                c.create_line(rax,ray,rx,ry,fill='#0f766e',width=2)
                c.create_oval(rx-7,ry-7,rx+7,ry+7,fill='#ffffff',outline='#0f766e',width=3)
                c.create_rectangle(sx-7,sy-7,sx+7,sy+7,fill='#0f766e',outline='#ffffff',width=2)
                o=self.project.objects[sel]
                c.create_text(rx+14,ry,text=f'{o.rotation_deg:.1f}°',anchor='w',fill='#0f766e',font=('Segoe UI',9,'bold'))
                c.create_text(sx-10,sy+12,text=f'{o.scale:.3f}×',anchor='ne',fill='#0f766e',font=('Segoe UI',9,'bold'))
        c.create_text(ox+8,oy+8,text='ЛКМ: двигать  •  ○: вращать  •  ■: масштаб  •  Shift при вращении: шаг 15°',anchor='nw',fill='#334155')

    def update_status(self):
        if self.board_ui.active:
            text,warn=self.board_ui.status_text();self.status.config(text=text);self.warn.config(text=warn,foreground='#b91c1c' if warn.startswith('⛔') else '#b45309');return
        try:
            if self.prepare_error:
                self.status.config(text=self.prepare_error);self.warn.config(text='');return
            paths=self.prepared_paths
            if not paths:
                self.status.config(text='Нет траекторий');self.warn.config(text='');return
            info=analyze_path_bounds(paths,self.project.printer);b=info['tool_bounds'];length=sum(path_length(p) for p in paths);m=self.project.pen
            est=length/max(0.1,m.work_speed)
            self.status.config(text=f'Траекторий: {len(paths)}   Длина рисования: {length:.1f} мм   ≈ {est:.0f} с   Перо: X {b[0]:.1f}…{b[2]:.1f}, Y {b[1]:.1f}…{b[3]:.1f} мм')
            if info['outside_physical']:
                self.warn.config(text='⛔ Траектория выходит ЗА ФИЗИЧЕСКИЕ ГРАНИЦЫ СТОЛА',foreground='#b91c1c')
            elif info['outside_safe']:
                self.warn.config(text='⚠ Траектория выходит за безопасную область',foreground='#b45309')
            else:
                self.warn.config(text='',foreground='#b45309')
        except Exception as e:self.status.config(text=str(e));self.warn.config(text='')
    def save_project(self):
        self.sync_pen();f=self.current_file or filedialog.asksaveasfilename(defaultextension='.silk',filetypes=[('Sibir Silk project','*.silk')]);
        if f:save_project(self.project,f);self.current_file=f
    def open_project(self):
        f=filedialog.askopenfilename(filetypes=[('Проекты','*.silk *.ncut'),('Sibir Silk project','*.silk'),('Sibir Cut project','*.ncut')]);
        if f:
            try:self.project=load_project(f);self.current_file=f;self.board_ui._failed=None;self.refresh_all()
            except Exception as e:messagebox.showerror('Проект',str(e))
    def printer_profile(self):
        w=tk.Toplevel(self);w.title('Профиль оборудования — Bambu Lab A1 + UMTS');w.geometry('760x760');w.transient(self);w.grab_set();p=self.project.printer
        outer=ttk.Frame(w,padding=10);outer.pack(fill='both',expand=True);canvas=tk.Canvas(outer,highlightthickness=0);sb=ttk.Scrollbar(outer,orient='vertical',command=canvas.yview);inner=ttk.Frame(canvas);inner.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')));canvas.create_window((0,0),window=inner,anchor='nw');canvas.configure(yscrollcommand=sb.set);canvas.pack(side='left',fill='both',expand=True);sb.pack(side='right',fill='y')
        vals={}
        fields=[('name','Название'),('bed_width','Ширина поля, мм'),('bed_height','Высота поля, мм'),('margin_left','Отступ слева'),('margin_right','Отступ справа'),('margin_bottom','Отступ снизу'),('margin_top','Отступ сверху'),('park_x','Парковка установки X'),('park_y','Парковка установки Y'),('install_wait_seconds','Ожидание установки UMTS, сек'),('remove_wait_seconds','Ожидание снятия UMTS, сек'),('max_work_speed','Макс. рабочая скорость'),('max_travel_speed','Макс. холостая скорость'),('max_accel','Макс. ускорение'),('min_z','Минимальный Z'),('max_z','Максимальный Z')]
        for key,lab in fields:
            r=ttk.Frame(inner);r.pack(fill='x',pady=2);ttk.Label(r,text=lab,width=29).pack(side='left');v=tk.StringVar(value=str(getattr(p,key)));ttk.Entry(r,textvariable=v).pack(side='left',fill='x',expand=True);vals[key]=v
        ttk.Label(inner,text='Offset X/Y и Z пера настраиваются в мастере «Калибровка» и применяются автоматически.',foreground='#475569',wraplength=700).pack(fill='x',anchor='w',pady=(8,4))
        ttk.Label(inner,text='Стартовый G-code',style='Title.TLabel').pack(anchor='w',pady=(10,2));start=tk.Text(inner,height=12,wrap='none');start.pack(fill='x');start.insert('1.0',p.start_template)
        ttk.Label(inner,text='Конечный G-code',style='Title.TLabel').pack(anchor='w',pady=(10,2));end=tk.Text(inner,height=9,wrap='none');end.pack(fill='x');end.insert('1.0',p.end_template)
        bar=ttk.Frame(inner);bar.pack(fill='x',pady=10)
        def apply():
            self.checkpoint()
            try:
                for k,v in vals.items():setattr(p,k,v.get() if k=='name' else float(v.get()))
                p.start_template=start.get('1.0','end-1c');p.end_template=end.get('1.0','end-1c');p.apply_tool_calibration()
                w.destroy();self.refresh_all()
            except Exception as e:messagebox.showerror('Профиль',str(e),parent=w)
        def exportp():
            f=filedialog.asksaveasfilename(parent=w,defaultextension='.json',filetypes=[('JSON','*.json')]);
            if f:Path(f).write_text(json.dumps(p.to_dict(),ensure_ascii=False,indent=2),encoding='utf-8')
        def importp():
            f=filedialog.askopenfilename(parent=w,filetypes=[('JSON','*.json')]);
            if not f:return
            try:self.checkpoint();self.project.printer=type(p).from_dict(json.loads(Path(f).read_text(encoding='utf-8')));w.destroy();self.refresh_all()
            except Exception as e:messagebox.showerror('Профиль',str(e),parent=w)
        ttk.Button(bar,text='Импорт профиля',command=importp).pack(side='left');ttk.Button(bar,text='Экспорт профиля',command=exportp).pack(side='left',padx=4);ttk.Button(bar,text='Применить',command=apply).pack(side='right')
    def animate_preview(self):
        paths=self.prepared_paths
        if not paths:return
        self.draw();p=self.project.printer;ox,oy=self.origin;z=self.zoom
        def pt(x,y):return ox+x*z,oy+(p.bed_height-y)*z
        seq=[];prev=(p.park_x,p.park_y)
        for path in paths:
            seq.append(('travel',prev,path[0]));seq.extend(('cut',a,b) for a,b in zip(path,path[1:]));prev=path[-1]
        state={'i':0}
        def step():
            if state['i']>=len(seq):return
            typ,a,b=seq[state['i']];A=pt(*a);B=pt(*b);self.canvas.create_line(*A,*B,fill='#2563eb' if typ=='travel' else '#dc2626',width=3);self.canvas.delete('tool');x,y=B;self.canvas.create_oval(x-4,y-4,x+4,y+4,fill='#16a34a',outline='',tags='tool');state['i']+=1;self.after(35,step)
        step()

    def export(self,show_message=True):
        try:
            self.sync_pen();self.apply_active_tool_calibration();paths=prepare_paths(self.project.objects)
            if not paths:raise GCodeError('Нет траекторий для экспорта')
            info=analyze_path_bounds(paths,self.project.printer)
            if info['outside_physical'] or info['outside_safe']:
                x0,y0,x1,y1=info['tool_bounds'];nx0,ny0,nx1,ny1=info.get('nozzle_bounds',(x0,y0,x1,y1));l,b,r,t=self.project.printer.safe_bounds
                messagebox.showwarning(
                    'Траектория выходит за границы',
                    f'Экспорт остановлен.\n\nКончик пера:\nX {x0:.2f}…{x1:.2f} мм\nY {y0:.2f}…{y1:.2f} мм\n\nПоложение сопла после компенсации Offset:\nX {nx0:.2f}…{nx1:.2f} мм\nY {ny0:.2f}…{ny1:.2f} мм\n\nБезопасная область пера:\nX {l:.2f}…{r:.2f} мм\nY {b:.2f}…{t:.2f} мм\n\nПереместите или уменьшите объект.',
                    parent=self
                )
                return None
            g,stats=generate_gcode(paths,self.project.printer,self.project.pen,air_test=False)
            f=filedialog.asksaveasfilename(defaultextension='.gcode',filetypes=[('A1 direct G-code','*.gcode')])
            if not f:return None
            orca_preview=None;raw_gcode=f
            Path(f).write_text(g,encoding='utf-8')
            root=str(Path(f).with_suffix(''))
            orca_preview=root+'_ORCA_PREVIEW.3mf'
            build_orca_preview_3mf(orca_preview,paths)
            report=Path(f+'.report.json');report.write_text(json.dumps({'pen':self.project.pen.to_dict(),'printer':self.project.printer.to_dict(),'draw_length_mm':stats.draw_length_mm,'travel_length_mm':stats.travel_length_mm,'estimated_seconds':stats.estimated_seconds,'bounds':stats.bounds,'orca_preview':orca_preview,'raw_gcode':raw_gcode},ensure_ascii=False,indent=2),encoding='utf-8')
            self.last_export_path=f
            if show_message:
                kind='задание'
                extra=''
                if orca_preview:
                    extra=f'\n\nДля A1: {f}\nДля просмотра формы в Orca: {orca_preview}'
                messagebox.showinfo('Экспорт',f'Готово: {kind}.{extra}\n\nВАЖНО: рабочий .gcode запускайте прямо с карты памяти на экране A1. Не открывайте его в Orca и не нарезайте заново. *_ORCA_PREVIEW.3mf — только визуальный просмотр.')
            return f
        except Exception as e:
            messagebox.showerror('Экспорт заблокирован',str(e));return None

    def export_and_send(self):
        path=self.export(show_message=False)
        if path:
            upload_path_via_lan(self,path,parent=self)

def calibration_gui_self_test():
    """Smoke-test the full 0.3 main shell without opening network dialogs."""
    app=None
    try:
        app=App()
        app._auto_connect_started=True
        app.update_idletasks()
        if not hasattr(app,'printer_chip') or not hasattr(app,'slice_btn') or not hasattr(app,'send_btn'):
            raise RuntimeError('Slicer shell controls were not created')
        app.pen_press.set(0.2);app.apply_job_settings()
        if abs(app.project.pen.drawing_press_depth-0.2)>1e-9:
            raise RuntimeError('Pen settings were not applied')
        app.project.objects=[SceneObject('transform-smoke',[[(20.0,20.0),(50.0,20.0),(45.0,40.0),(20.0,20.0)]])]
        app.refresh_all();app.listbox.selection_set(0);app.listbox.activate(0);app.load_obj_fields();app.update_idletasks()
        handles=app._transform_handles(0)
        if not handles or 'rotate' not in handles or 'scale' not in handles:
            raise RuntimeError('Live transform handles were not created')
        from .lan_checks import lan_dialog_self_test
        lan_dialog_self_test(app)
        _board_mode_self_test(app)
    finally:
        if app is not None:
            try:app.destroy()
            except Exception:pass

def _board_mode_self_test(app):
    """Board (Gerber) mode on the synthetic board: load, draw, select a line, build the three jobs."""
    import tempfile,types
    from . import sample_board as sb
    from .models import BoardSettings
    tmp=Path(tempfile.mkdtemp(prefix='sibir-silk-ui-'));z=tmp/'demo.zip';z.write_bytes(sb.sample_zip_bytes())
    saved=copy.deepcopy(app.project.printer)
    try:
        p=app.project.printer;p.set_tool_calibration('pen',offset_x=0.0,offset_y=-32.0,z=4.0,safe_z=9.0,xy_calibrated=True,z_calibrated=True);p.apply_tool_calibration()
        app.project.objects=[];app.project.board=BoardSettings(archive=str(z))
        bu=app.board_ui;bu.load_sync();app.refresh_all();app.update_idletasks()
        a=bu.analysis
        if a is None or not a.paths or len(a.reg_holes)<2:raise RuntimeError('Board mode: sample board not analysed')
        if not app.board_frame.winfo_ismapped() and app.svg_job_frame.winfo_ismapped():raise RuntimeError('Board panel not shown')
        g1,_,z1=bu.build_gcode('marks',False);g2,_,z2=bu.build_gcode('silk',False)
        if abs(z1-4.0)>1e-9 or abs(z2-5.6)>1e-9:raise RuntimeError(f'Board job Z wrong: {z1}, {z2}')
        m=bu.mapper();cx,cy=app._bed_to_canvas(*m(*a.paths[0][0]));ev=types.SimpleNamespace(x=cx,y=cy)
        bu.on_press(ev);bu.on_release(ev)
        if bu.selected!={0}:raise RuntimeError(f'Click selection wrong: {bu.selected}')
        g3,_,_=bu.build_gcode('redraw',False)
        if g3.count('tool down')!=1+app.project.board.prime_strokes:raise RuntimeError(f"Redraw job wrong: {g3.count('tool down')} pen-downs")
        bu.close(ask=False);app.update_idletasks()
        if app.project.board is not None:raise RuntimeError('Board not closed')
    finally:
        app.project.printer=saved;app.project.board=None

def main():
    App().mainloop()
if __name__=='__main__':main()
