# app/ecg_calipers_panel.py
from __future__ import annotations
from pathlib import Path
import csv
from collections import OrderedDict
import numpy as np
from scipy.signal import butter, filtfilt, iirnotch, find_peaks
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QFileDialog,QComboBox,
    QCheckBox,QSlider,QTableWidget,QTableWidgetItem,QHeaderView,QSplitter,QFrame
)
import pyqtgraph as pg
from app.theme import BLACK_OPAL, get_plot_palette

MARKERS=OrderedDict([
    ('baseline','Baseline'),('p_onset','P onset'),('p_peak','P peak'),('p_offset','P offset'),
    ('qrs_onset','QRS onset'),('q_nadir','Q'),('r_peak','R'),('s_nadir','S'),('j_point','J'),
    ('t_onset','T onset'),('t_peak','T peak'),('t_offset','T offset')
])
MARKER_COLORS={
    'baseline':'#25D8FF','p_onset':'#50C878','p_peak':'#50C878','p_offset':'#50C878',
    'qrs_onset':'#9B6DFF','q_nadir':'#9B6DFF','r_peak':'#D4AF37','s_nadir':'#FF3FCB',
    'j_point':'#25D8FF','t_onset':'#3D7BFF','t_peak':'#3D7BFF','t_offset':'#3D7BFF'
}

def _sf(v):
    try:
        if v is None or str(v).strip()=='': return np.nan
        return float(v)
    except Exception:
        return np.nan

class ECGCalipersPanel(QWidget):
    # OPL_CALIPERS_V24B_RDETECT_TABLESTYLE_20260818
    # OPL_CALIPERS_V23_MANUAL_R_OVERRIDE_20260818
    # OPL_CALIPERS_V21_TRANSACTIONAL_20260818
    WINDOW_S=5.0
    def __init__(self,parent=None):
        super().__init__(parent)
        self.c=BLACK_OPAL; self.pp=get_plot_palette('dark')
        self.current_path=None; self.time_s=np.array([]); self.channels={}; self.filtered={}
        self.fs=500.0; self.r_peaks=np.array([],dtype=int); self.annotations={}
        self.active_marker=None; self.selected_beat=None; self.window_start_s=0.0; self.manual_view=False  # OPL_CALIPERS_V22_DRAG_SCALE_20260818

        root=QVBoxLayout(self); root.setContentsMargins(7,7,7,7); root.setSpacing(5)
        top=QHBoxLayout()
        title=QLabel('ECG Calipers'); title.setStyleSheet(f"font-size:17px;font-weight:700;color:{self.c['gold']};")
        top.addWidget(title)
        sub=QLabel('5-second continuous ECG morphology measurement — mark real complexes directly.')
        sub.setStyleSheet(f"color:{self.c['text_secondary']};"); top.addWidget(sub); top.addStretch(1)
        self.load_btn=QPushButton('Load raw.csv…'); self.load_btn.setObjectName('primaryButton'); self.load_btn.clicked.connect(self.load_csv_dialog); top.addWidget(self.load_btn)
        root.addLayout(top)

        sf=QFrame(); sf.setObjectName('contentFrame'); s=QHBoxLayout(sf); s.setContentsMargins(8,5,8,5)
        s.addWidget(QLabel('Channel')); self.channel_box=QComboBox(); self.channel_box.currentIndexChanged.connect(self.channel_changed); s.addWidget(self.channel_box)
        self.notch_box=QCheckBox('50 Hz notch'); self.notch_box.setChecked(True); self.notch_box.stateChanged.connect(self.channel_changed); s.addWidget(self.notch_box)
        self.raw_box=QCheckBox('Show raw'); self.raw_box.stateChanged.connect(self.redraw); s.addWidget(self.raw_box)
        self.reset_view_btn=QPushButton('Reset view'); self.reset_view_btn.clicked.connect(self.reset_view); s.addWidget(self.reset_view_btn)
        s.addSpacing(12)
        self.prev_btn=QPushButton('◀ 5 s'); self.prev_btn.clicked.connect(self.previous_window); s.addWidget(self.prev_btn)
        self.window_label=QLabel('0.0–5.0 s'); self.window_label.setStyleSheet(f"color:{self.c['gold']};font-weight:700;"); s.addWidget(self.window_label)
        self.next_btn=QPushButton('5 s ▶'); self.next_btn.clicked.connect(self.next_window); s.addWidget(self.next_btn)
        self.slider=QSlider(Qt.Horizontal); self.slider.setMinimum(0); self.slider.setMaximum(0); self.slider.setSingleStep(10); self.slider.setPageStep(50); self.slider.valueChanged.connect(self.slider_changed); s.addWidget(self.slider,1)
        self.source_status=QLabel('No recording loaded'); self.source_status.setStyleSheet(f"color:{self.c['text_muted']};"); s.addWidget(self.source_status)
        root.addWidget(sf)

        mf=QFrame(); mf.setObjectName('contentFrame'); ml=QVBoxLayout(mf); ml.setContentsMargins(8,5,8,5); ml.setSpacing(4)
        r1=QHBoxLayout(); r1.addWidget(QLabel('Marker')); self.marker_buttons={}
        for key in ['baseline','p_onset','p_peak','p_offset','qrs_onset','q_nadir','r_peak','s_nadir','j_point']:
            b=QPushButton(MARKERS[key]); b.setCheckable(True); b.clicked.connect(lambda checked,k=key:self.set_marker_mode(k)); self.marker_buttons[key]=b; r1.addWidget(b)
        ml.addLayout(r1)
        r2=QHBoxLayout(); r2.addWidget(QLabel('T wave'))
        for key in ['t_onset','t_peak','t_offset']:
            b=QPushButton(MARKERS[key]); b.setCheckable(True); b.clicked.connect(lambda checked,k=key:self.set_marker_mode(k)); self.marker_buttons[key]=b; r2.addWidget(b)
        r2.addSpacing(12)
        cb=QPushButton('Clear selected beat'); cb.clicked.connect(self.clear_selected_beat); r2.addWidget(cb)
        cw=QPushButton('Clear window annotations'); cw.clicked.connect(self.clear_window_annotations); r2.addWidget(cw)
        r2.addStretch(1); self.marker_status=QLabel('Click a beat to select it, or choose a marker and click directly on the ECG.'); self.marker_status.setStyleSheet(f"color:{self.c['cyan']};"); r2.addWidget(self.marker_status)
        ml.addLayout(r2); root.addWidget(mf)

        split=QSplitter(Qt.Vertical)
        self.plot=pg.PlotWidget(); self._style_plot(); self.plot.scene().sigMouseClicked.connect(self.plot_clicked); split.addWidget(self.plot)
        lower=QWidget(); ll=QVBoxLayout(lower); ll.setContentsMargins(0,0,0,0); ll.setSpacing(3)
        th=QHBoxLayout(); lab=QLabel('Waveform parameters — current 5-second window'); lab.setStyleSheet(f"font-weight:700;color:{self.c['gold']};"); th.addWidget(lab); th.addStretch(1)
        self.summary_label=QLabel('No annotated beats'); self.summary_label.setStyleSheet(f"color:{self.c['emerald']};"); th.addWidget(self.summary_label); ll.addLayout(th)
        self.table=QTableWidget(0,12); self.table.setHorizontalHeaderLabels(['Beat','R time','P dur','PR','QRS','QT','ST seg','P amp','R amp','S amp','T amp','Markers']); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents); self.table.horizontalHeader().setStretchLastSection(True); self.table.setSelectionBehavior(QTableWidget.SelectRows); self.table.setEditTriggers(QTableWidget.NoEditTriggers); self.table.cellClicked.connect(self.table_row_clicked); ll.addWidget(self.table)
        # OPL_CALIPERS_V24B_TABLESTYLE_20260818
        # OPL_CALIPERS_V24C_TABLE_HOTFIX_20260819
        self.table.setStyleSheet("""
            QTableWidget {
                background-color: #0B0F14;
                alternate-background-color: #10161D;
                color: #E6EDF3;
                gridline-color: #29323C;
                border: 1px solid #29323C;
                selection-background-color: #D4AF37;
                selection-color: #090C10;
            }
            QHeaderView::section {
                background-color: #151B22;
                color: #D4AF37;
                border: 1px solid #29323C;
                padding: 5px 7px;
                font-weight: 700;
            }
            QTableCornerButton::section {
                background-color: #151B22;
                border: 1px solid #29323C;
            }
        """)
        self.table.setAlternatingRowColors(True)
        split.addWidget(lower); split.setStretchFactor(0,4); split.setStretchFactor(1,2); split.setSizes([620,260]); root.addWidget(split,1)
        ins=QLabel('Workflow: inspect the whole 5 s strip → choose a marker → click that landmark on any beat. OPL associates it with the nearest detected R peak. Annotate as many beats as needed; the table reports each beat and summarizes the pattern across this 5 s window. No waveform averaging or time warping is used.'); ins.setWordWrap(True); ins.setStyleSheet(f"color:{self.c['text_secondary']};"); root.addWidget(ins)

    def _style_plot(self):
        self.plot.setBackground(self.pp['background']); self.plot.showGrid(x=True,y=True,alpha=0.18); self.plot.setLabel('bottom','Time',units='s'); self.plot.setLabel('left','Amplitude',units='raw ADC'); self.plot.getAxis('left').enableAutoSIPrefix(False); self.plot.getViewBox().setMouseEnabled(x=True,y=True); self.plot.getViewBox().sigRangeChangedManually.connect(self._manual_view_changed)
        for n in ('left','bottom'):
            a=self.plot.getAxis(n); a.setPen(pg.mkPen(self.c['text_secondary'])); a.setTextPen(pg.mkPen(self.c['text_secondary']))

    def _manual_view_changed(self,*args):
        self.manual_view=True

    def reset_view(self):
        self.manual_view=False
        self.redraw()

    def _marker_line_moved(self,beat,key,line):
        try:
            if beat not in self.annotations or key not in self.annotations[beat]:
                return
            if key=='baseline':
                old_t,_=self.annotations[beat][key]
                new_y=float(line.value())
                self.annotations[beat][key]=(float(old_t),new_y)
                self.marker_status.setText(f'Beat {beat}: Baseline = {new_y:.1f} raw')
            else:
                new_t=float(line.value())
                s,e=self.window_bounds()
                new_t=max(s,min(e,new_t))
                y=self._filtered_signal(self.current_channel_key())
                idx=int(np.nanargmin(np.abs(self.time_s-new_t)))
                tx=float(self.time_s[idx]); yy=float(y[idx])
                self.annotations[beat][key]=(tx,yy)
                self.marker_status.setText(f'Beat {beat}: {MARKERS.get(key,key)} = {tx:.4f} s')
            keep=self.manual_view
            self.redraw()
            self.manual_view=keep
            self.refresh_table()
        except Exception as exc:
            self.marker_status.setText(f'Drag update failed: {exc}')

    def load_csv_dialog(self):
        p,_=QFileDialog.getOpenFileName(self,'Choose OPL raw.csv','','CSV files (*.csv);;All files (*)')
        if p:self.load_raw_csv(p)

    def load_raw_csv(self,path):
        path=Path(path)
        if not path.exists(): raise FileNotFoundError(str(path))
        with path.open('r',newline='',encoding='utf-8-sig',errors='replace') as f:
            rd=csv.DictReader(f); rows=list(rd); cols=rd.fieldnames or []
        if not rows: raise ValueError('CSV contains no rows.')
        cm={str(c).lower().strip():c for c in cols}
        def col(name):
            c=cm.get(name); return None if c is None else np.asarray([_sf(r.get(c)) for r in rows],dtype=float)
        t=None
        for name,scale in [('time_s',1),('device_time_s',1),('time_ms',1e-3),('device_time_ms',1e-3),('time_us',1e-6),('device_time_us',1e-6)]:
            v=col(name)
            if v is not None and np.isfinite(v).sum()>2: t=v*scale; break
        if t is None:
            sm=col('sample'); sm=np.arange(len(rows),dtype=float) if sm is None else sm; t=sm/500.0
        ft=np.isfinite(t); t=t-float(t[ft][0])
        chans={}
        for ch in ('ch1','ch2','ch3','ch4','ch5','ch6'):
            v=col(ch)
            if v is not None and np.isfinite(v).sum()>10: chans[ch]=v
        if not chans: raise ValueError('No usable ch1..ch6 columns found.')
        dt=np.diff(t[np.isfinite(t)]); dt=dt[np.isfinite(dt)&(dt>0)]; self.fs=1/float(np.median(dt)) if len(dt) else 500.0
        self.current_path=path; self.time_s=t; self.channels=chans; self.filtered={}; self.annotations={}; self.selected_beat=None; self.active_marker=None
        self.channel_box.blockSignals(True); self.channel_box.clear()
        if all(k in chans for k in ('ch1','ch2','ch3')):
            self.channel_box.addItem('Lead I  (ch1)','ch1'); self.channel_box.addItem('Lead II (ch2)','ch2'); self.channel_box.addItem('Lead III (ch3)','ch3')
            for ch in chans:
                if ch not in ('ch1','ch2','ch3'): self.channel_box.addItem(ch,ch)
        else:
            for ch in chans:self.channel_box.addItem(ch,ch)
        self.channel_box.blockSignals(False)
        dur=float(np.nanmax(t)-np.nanmin(t)); max_start=max(0,dur-self.WINDOW_S); self.slider.blockSignals(True); self.slider.setMaximum(int(round(max_start*10))); self.slider.setValue(0); self.slider.blockSignals(False); self.window_start_s=0.0
        self.source_status.setText(f'{path.name} | {len(t)} samples | {self.fs:.1f} Hz | {dur:.1f} s'); self.channel_changed()

    def current_channel_key(self):
        d=self.channel_box.currentData()
        if d:return str(d)
        tx=self.channel_box.currentText()
        for ch in self.channels:
            if ch in tx:return ch
        return tx

    def _filtered_signal(self,ch):
        key=(ch,bool(self.notch_box.isChecked()))
        if key in self.filtered:return self.filtered[key]
        y=np.asarray(self.channels[ch],dtype=float).copy(); f=np.isfinite(y)
        if f.sum()<10:self.filtered[key]=y; return y
        if not f.all():
            x=np.arange(len(y)); y=np.interp(x,x[f],y[f])
        y=y-np.nanmedian(y); nyq=self.fs/2; low=0.5/nyq; high=40/nyq
        if 0<low<high<1:
            b,a=butter(4,[low,high],btype='bandpass'); y=filtfilt(b,a,y)
        if self.notch_box.isChecked() and self.fs>120:
            w0=50/nyq
            if 0<w0<1:
                b,a=iirnotch(w0,30); y=filtfilt(b,a,y)
        self.filtered[key]=y; return y

    def detect_r_peaks(self):
        """
        Calipers v2.4b R detector.

        Detect the QRS event polarity-independently, then choose the positive
        R maximum inside that QRS neighbourhood when one is present. This
        prevents a deep S nadir from being used as the automatic R reference.

        Manual R remains authoritative and freely draggable.
        """
        if not self.channels:
            self.r_peaks=np.array([],dtype=int)
            return

        ch=self.current_channel_key()
        y=np.asarray(self._filtered_signal(ch),dtype=float)

        if len(y)<max(20,int(0.5*self.fs)):
            self.r_peaks=np.array([],dtype=int)
            return

        centre=float(np.nanmedian(y))
        dev=np.abs(y-centre)

        # QRS-event detector. Absolute deviation makes beat detection
        # independent of displayed ECG polarity.
        spread=float(np.nanpercentile(dev,99)-np.nanpercentile(dev,20))
        prom=max(12.0,0.18*spread)

        events,_=find_peaks(
            dev,
            distance=max(1,int(round(0.35*self.fs))),
            prominence=prom,
        )

        qrs_radius=max(3,int(round(0.090*self.fs)))
        refined=[]

        for event in events:
            a=max(0,int(event)-qrs_radius)
            b=min(len(y),int(event)+qrs_radius+1)
            seg=np.asarray(y[a:b],dtype=float)

            if len(seg)<3 or not np.isfinite(seg).any():
                continue

            local_centre=float(np.nanmedian(seg))
            pos_local=int(np.nanargmax(seg))
            neg_local=int(np.nanargmin(seg))
            pos_amp=float(seg[pos_local]-local_centre)
            neg_amp=float(local_centre-seg[neg_local])

            # Prefer positive R even when S is deeper.
            if pos_amp>0 and pos_amp>=0.20*max(neg_amp,1e-9):
                idx=a+pos_local
            else:
                # QS/predominantly negative complex: use dominant QRS
                # deflection only as a navigation anchor.
                idx=a+int(np.nanargmax(np.abs(seg-local_centre)))

            refined.append(int(idx))

        if not refined:
            self.r_peaks=np.array([],dtype=int)
            return

        refined=np.asarray(sorted(set(refined)),dtype=int)

        # Merge accidental duplicates created by local refinement.
        min_sep=max(1,int(round(0.30*self.fs)))
        cleaned=[]
        for idx in refined:
            if not cleaned or idx-cleaned[-1]>=min_sep:
                cleaned.append(int(idx))
            else:
                prev=cleaned[-1]
                # Prefer the more positive candidate when the same QRS
                # generated two nearby candidates.
                if y[idx]>y[prev]:
                    cleaned[-1]=int(idx)

        self.r_peaks=np.asarray(cleaned,dtype=int)

    def channel_changed(self):
        if not self.channels:return
        self.filtered={}; self.detect_r_peaks(); self.manual_view=False; self.redraw(); self.refresh_table()

    def slider_changed(self,v): self.window_start_s=float(v)/10.0; self.manual_view=False; self.redraw(); self.refresh_table()
    def previous_window(self): self.slider.setValue(int(round(max(0,self.window_start_s-self.WINDOW_S)*10)))
    def next_window(self): self.slider.setValue(int(round(min(self.slider.maximum()/10.0,self.window_start_s+self.WINDOW_S)*10)))
    def window_bounds(self): return float(self.window_start_s),float(self.window_start_s)+self.WINDOW_S
    def beats_in_window(self):
        s,e=self.window_bounds(); out=[]
        for n,idx in enumerate(self.r_peaks,start=1):
            if 0<=idx<len(self.time_s):
                rt=float(self.time_s[idx])
                if s<=rt<e:out.append((n,int(idx),rt))
        return out

    def set_marker_mode(self,key):
        self.active_marker=key
        for k,b in self.marker_buttons.items(): b.blockSignals(True); b.setChecked(k==key); b.blockSignals(False)
        self.marker_status.setText(f'{MARKERS[key]}: click the point directly on any ECG complex in the 5-second strip.')

    def _local_r_from_click(self,t_click):
        if len(self.time_s)<3 or not self.channels:return (None,None)
        y=self._filtered_signal(self.current_channel_key())
        t_click=float(t_click)
        a=int(np.searchsorted(self.time_s,t_click-0.42,side='left'))
        z=int(np.searchsorted(self.time_s,t_click+0.42,side='right'))
        a=max(0,a); z=min(len(y),z)
        if z-a<max(5,int(0.10*self.fs)):return (None,None)
        seg=np.asarray(y[a:z],dtype=float)
        if not np.isfinite(seg).any():return (None,None)
        cen=float(np.nanmedian(seg))
        cand=a+int(np.nanargmax(np.abs(seg-cen)))
        if len(self.r_peaks):
            j=int(np.argmin(np.abs(self.r_peaks-cand)))
            g=int(self.r_peaks[j])
            if abs(g-cand)<=int(round(0.22*self.fs)):
                return (j+1,g)
        self.r_peaks=np.sort(np.unique(np.append(self.r_peaks,cand))).astype(int)
        j=int(np.argmin(np.abs(self.r_peaks-cand)))
        return (j+1,int(self.r_peaks[j]))

    def _nearest_beat_number(self,t):
        if len(self.r_peaks)==0:return None
        pts=self.time_s[self.r_peaks]; i=int(np.nanargmin(np.abs(pts-float(t)))); rr=np.diff(pts); med=float(np.nanmedian(rr[np.isfinite(rr)&(rr>0)])) if len(rr) else 1.0
        return None if abs(float(pts[i])-float(t))>max(0.50,0.60*med) else i+1

    def plot_clicked(self,event):
        if not self.channels:return
        try:
            pos=event.scenePos(); vb=self.plot.getViewBox()
            if not self.plot.sceneBoundingRect().contains(pos):return
            t=float(vb.mapSceneToView(pos).x()); s,e=self.window_bounds()
            if not s<=t<=e:return
            beat,snapped_r=self._local_r_from_click(t)
            if beat is None:
                beat=self._nearest_beat_number(t); snapped_r=None
            if beat is None:self.marker_status.setText('Could not identify the R peak belonging to this complex.'); return
            self.selected_beat=beat
            if self.active_marker is None:self.marker_status.setText(f'Beat {beat} selected. Choose a marker.'); self.redraw(); self.refresh_table(); return
            y=self._filtered_signal(self.current_channel_key()); idx=int(np.nanargmin(np.abs(self.time_s-t))); tx=float(self.time_s[idx]); yy=float(y[idx])
            if self.active_marker=='r_peak':
                # User clicked near the R wave. Find the strongest local QRS
                # deflection in a narrow ±70 ms window, then allow free manual
                # dragging afterwards.
                radius=max(2,int(round(0.070*self.fs)))
                a=max(0,idx-radius); z=min(len(y),idx+radius+1)
                seg=np.asarray(y[a:z],dtype=float)
                if len(seg):
                    cen=float(np.nanmedian(seg))
                    idx=a+int(np.nanargmax(np.abs(seg-cen)))
                    tx=float(self.time_s[idx]); yy=float(y[idx])
            self.annotations.setdefault(beat,{})[self.active_marker]=(tx,yy)
            if self.active_marker=='baseline':
                self.marker_status.setText(f'Beat {beat}: Baseline = {yy:.1f} raw')
            else:
                self.marker_status.setText(f'Beat {beat}: {MARKERS[self.active_marker]} = {tx:.4f} s')
            self.redraw(); self.refresh_table()
        except Exception as exc:self.marker_status.setText(f'Marker placement failed: {exc}')

    def clear_selected_beat(self):
        if self.selected_beat is None:self.marker_status.setText('No beat selected.'); return
        self.annotations.pop(int(self.selected_beat),None); self.marker_status.setText(f'Cleared Beat {self.selected_beat}.'); self.redraw(); self.refresh_table()
    def clear_window_annotations(self):
        for b,_,_ in self.beats_in_window():self.annotations.pop(b,None)
        self.marker_status.setText('Cleared annotations in current 5-second window.'); self.redraw(); self.refresh_table()

    def _m(self,b,k): return self.annotations.get(b,{}).get(k)
    def _dt(self,a,b): return None if a is None or b is None else (float(b[0])-float(a[0]))*1000.0
    def _baseline(self,b):
        p=self._m(b,'baseline')
        if p is not None:return float(p[1])
        if not (1<=b<=len(self.r_peaks)):return None
        r=int(self.r_peaks[b-1]); a=max(0,r-int(round(0.20*self.fs))); z=max(a+1,r-int(round(0.12*self.fs))); y=self._filtered_signal(self.current_channel_key()); return None if z<=a else float(np.nanmedian(y[a:z]))

    def beat_metrics(self,b):
        m=self.annotations.get(b,{}); base=self._baseline(b); r=m.get('r_peak')
        if r is None and 1<=b<=len(self.r_peaks):
            i=int(self.r_peaks[b-1]); r=(float(self.time_s[i]),float(self._filtered_signal(self.current_channel_key())[i]))
        def amp(p): return None if p is None or base is None else float(p[1])-base
        return {'r_time':None if r is None else float(r[0]),'p_dur':self._dt(m.get('p_onset'),m.get('p_offset')),'pr':self._dt(m.get('p_onset'),m.get('qrs_onset')),'qrs':self._dt(m.get('qrs_onset'),m.get('j_point')),'qt':self._dt(m.get('qrs_onset'),m.get('t_offset')),'st':self._dt(m.get('j_point'),m.get('t_onset')),'p_amp':amp(m.get('p_peak')),'r_amp':amp(r),'s_amp':amp(m.get('s_nadir')),'t_amp':amp(m.get('t_peak')),'marker_count':len(m)}
    @staticmethod
    def _fmt(v): return '—' if v is None or not np.isfinite(v) else f'{float(v):.1f}'

    def refresh_table(self):
        self.table.setRowCount(0); rows=self.beats_in_window(); mets=[]
        for ri,(b,_,rt) in enumerate(rows):
            m=self.beat_metrics(b); mets.append(m); self.table.insertRow(ri); vals=[str(b),f'{rt:.3f}',self._fmt(m['p_dur']),self._fmt(m['pr']),self._fmt(m['qrs']),self._fmt(m['qt']),self._fmt(m['st']),self._fmt(m['p_amp']),self._fmt(m['r_amp']),self._fmt(m['s_amp']),self._fmt(m['t_amp']),f"{m['marker_count']}/12"]
            for c,v in enumerate(vals):
                it=QTableWidgetItem(v); it.setTextAlignment(Qt.AlignCenter); self.table.setItem(ri,c,it)
        annotated=sum(1 for b,_,_ in rows if b in self.annotations); parts=[f'{annotated}/{len(rows)} beats annotated'] if rows else ['No detected beats in this 5 s window']
        for key,label,unit in [('p_dur','P','ms'),('pr','PR','ms'),('qrs','QRS','ms'),('qt','QT','ms'),('t_amp','T amp','raw')]:
            a=np.asarray([m[key] for m in mets if m.get(key) is not None and np.isfinite(m[key])],dtype=float)
            if len(a):parts.append(f'{label} median {np.median(a):.1f} {unit}')
        self.summary_label.setText(' | '.join(parts))

    def table_row_clicked(self,row,col):
        it=self.table.item(row,0)
        if it is not None:self.selected_beat=int(it.text()); self.marker_status.setText(f'Beat {self.selected_beat} selected.'); self.redraw()

    def redraw(self):
        self.plot.clear()
        if not self.channels:return
        ch=self.current_channel_key(); yf=self._filtered_signal(ch); yr=np.asarray(self.channels[ch],dtype=float); s,e=self.window_bounds(); mask=np.isfinite(self.time_s)&(self.time_s>=s)&(self.time_s<=e)
        if mask.sum()<3:return
        if self.raw_box.isChecked():self.plot.plot(self.time_s[mask],yr[mask],pen=pg.mkPen(self.c['emerald'],width=1.0))
        self.plot.plot(self.time_s[mask],yf[mask],pen=pg.mkPen(self.c['gold'],width=1.5))
        for b,idx,rt in self.beats_in_window():
            sel=b==self.selected_beat; col=self.c['cyan'] if sel else self.c['border_bright']; ln=pg.InfiniteLine(pos=rt,angle=90,movable=False,pen=pg.mkPen(col,width=2 if sel else 1,style=Qt.DashLine)); ln.setZValue(5); self.plot.addItem(ln); txt=pg.TextItem(f'B{b}',color=self.c['cyan'] if sel else self.c['text_muted'],anchor=(0.5,1.15)); txt.setPos(rt,float(yf[idx])); txt.setZValue(10); self.plot.addItem(txt)
        for b,marks in self.annotations.items():
            if not (1<=b<=len(self.r_peaks)):continue
            rt=float(self.time_s[int(self.r_peaks[b-1])])
            if not s<=rt<e:continue
            for key,(tx,yy) in marks.items():
                co=MARKER_COLORS.get(key,self.c['magenta'])
                if key=='baseline':
                    if b==self.selected_beat:
                        ln=pg.InfiniteLine(pos=float(yy),angle=0,movable=True,pen=pg.mkPen(co,width=2,style=Qt.DashLine))
                        ln.setZValue(15)
                        ln.sigPositionChangeFinished.connect(lambda line,bb=b,kk=key:self._marker_line_moved(bb,kk,line))
                        self.plot.addItem(ln)
                        lab=pg.TextItem(f'Baseline B{b} — drag line',color=co,anchor=(0,1.15))
                        lab.setPos(s+0.03*(e-s),float(yy)); lab.setZValue(20); self.plot.addItem(lab)
                    continue
                vln=pg.InfiniteLine(pos=float(tx),angle=90,movable=True,pen=pg.mkPen(co,width=1.5,style=Qt.DashLine))
                vln.setZValue(16)
                vln.sigPositionChangeFinished.connect(lambda line,bb=b,kk=key:self._marker_line_moved(bb,kk,line))
                self.plot.addItem(vln)
                item=self.plot.plot([tx],[yy],pen=None,symbol='o',symbolSize=9,symbolBrush=pg.mkBrush(co),symbolPen=pg.mkPen(co))
                item.setZValue(20)
                lab=pg.TextItem(MARKERS.get(key,key),color=co,anchor=(0.5,1.4))
                lab.setPos(tx,yy); lab.setZValue(25); self.plot.addItem(lab)
        yv=yf[mask]; lo=float(np.nanpercentile(yv,1)); hi=float(np.nanpercentile(yv,99)); sp=max(hi-lo,1.0)
        self.plot.getViewBox().setLimits(xMin=s,xMax=e)
        if not self.manual_view:
            self.plot.setXRange(s,e,padding=0)
            self.plot.setYRange(lo-0.45*sp,hi+0.45*sp,padding=0)
        self.window_label.setText(f'{s:.1f}–{e:.1f} s')
        self.plot.getPlotItem().setTitle(
            f'{self.channel_box.currentText()} | filtered ECG | 5 s workspace | drag axes / mouse-wheel to scale | Reset view restores full strip',
            color=self.c['gold'],size='10pt'
        )
