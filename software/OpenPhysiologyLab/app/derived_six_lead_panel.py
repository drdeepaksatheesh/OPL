# app/derived_six_lead_panel.py
from pathlib import Path
import csv
import numpy as np
from scipy.signal import butter, filtfilt, iirnotch
from PyQt5.QtCore import Qt, QPointF
from PyQt5.QtGui import QColor, QPainter, QPen, QBrush, QFont
from PyQt5.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QFileDialog,QComboBox,QFrame,QSplitter,QCheckBox
import pyqtgraph as pg
from app.theme import BLACK_OPAL, get_plot_palette


def _safe_filter(x, fs):
    x=np.asarray(x,dtype=float)
    if x.size < max(50,int(fs)):
        return x-np.nanmedian(x)
    x=x-np.nanmedian(x)
    try:
        b,a=iirnotch(50.0/(fs/2.0),30.0); x=filtfilt(b,a,x)
    except Exception: pass
    try:
        b,a=butter(4,[0.5/(fs/2.0),40.0/(fs/2.0)],btype='band'); x=filtfilt(b,a,x)
    except Exception: pass
    return x

LEADS=['Lead I','Lead II','Lead III','aVR','aVL','aVF']
LEAD_META={
 'Lead I':{'kind':'RECORDED','axis':'0°','phys':'LA − RA','source':'ch1','positive':'LA','negative':'RA','formula':'I = LA − RA'},
 'Lead II':{'kind':'RECORDED','axis':'+60°','phys':'LL − RA','source':'ch2','positive':'LL','negative':'RA','formula':'II = LL − RA'},
 'Lead III':{'kind':'RECORDED','axis':'+120°','phys':'LL − LA','source':'ch3','positive':'LL','negative':'LA','formula':'III = LL − LA'},
 'aVR':{'kind':'DERIVED','axis':'−150°','phys':'RA − (LA + LL)/2','source':'−(I + II)/2','positive':'RA','negative':'(LA + LL)/2','formula':'aVR = −(I + II)/2'},
 'aVL':{'kind':'DERIVED','axis':'−30°','phys':'LA − (RA + LL)/2','source':'I − II/2','positive':'LA','negative':'(RA + LL)/2','formula':'aVL = I − II/2'},
 'aVF':{'kind':'DERIVED','axis':'+90°','phys':'LL − (RA + LA)/2','source':'II − I/2','positive':'LL','negative':'(RA + LA)/2','formula':'aVF = II − I/2'},
}

class LeadDiagram(QWidget):
    def __init__(self,colors,parent=None):
        super().__init__(parent); self.c=colors; self.lead='Lead I'; self.setMinimumHeight(245)
    def set_lead(self,lead): self.lead=lead; self.update()
    def q(self,key,fallback): return QColor(self.c.get(key,fallback))
    def paintEvent(self,event):
        from math import atan2,cos,sin,pi
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        w=float(self.width()); h=float(self.height()); cx=w*0.5
        head=QPointF(cx,h*0.18); sy=h*0.40; py=h*0.70
        pts={'RA':QPointF(cx-w*0.28,sy),'LA':QPointF(cx+w*0.28,sy),'RL':QPointF(cx-w*0.14,h*0.86),'LL':QPointF(cx+w*0.14,h*0.86)}
        p.setPen(QPen(self.q('border_bright','#39424D'),2)); p.setBrush(QBrush(self.q('surface_2','#111820')))
        p.drawEllipse(head,22,22); p.drawRoundedRect(int(cx-w*0.12),int(h*0.30),int(w*0.24),int(h*0.42),28,28)
        p.setPen(QPen(self.q('border_bright','#39424D'),3))
        p.drawLine(QPointF(cx-w*0.09,sy),pts['RA']); p.drawLine(QPointF(cx+w*0.09,sy),pts['LA'])
        p.drawLine(QPointF(cx-w*0.06,py),pts['RL']); p.drawLine(QPointF(cx+w*0.06,py),pts['LL'])
        meta=LEAD_META[self.lead]; pos=meta['positive']; refs={'aVR':('LA','LL'),'aVL':('RA','LL'),'aVF':('RA','LA')}
        for name,pt in pts.items():
            active=name==pos; ref_active=self.lead in refs and name in refs[self.lead]
            col=self.q('gold','#D4AF37') if active else (self.q('cyan','#25D8FF') if ref_active else self.q('text_secondary','#8B98A5'))
            p.setBrush(QBrush(col)); p.setPen(QPen(self.q('background','#0B0F14'),1)); p.drawEllipse(pt,7,7)
            p.setPen(QPen(self.q('text','#E6EDF3'),1)); p.setFont(QFont('Arial',9,QFont.Bold)); p.drawText(int(pt.x()+9),int(pt.y()+4),name)
        gold=self.q('gold','#D4AF37'); cyan=self.q('cyan','#25D8FF'); text=self.q('text','#E6EDF3')
        def arrow(a,b,dashed=False):
            p.setPen(QPen(gold,3,Qt.DashLine if dashed else Qt.SolidLine)); p.drawLine(a,b); ang=atan2(b.y()-a.y(),b.x()-a.x()); L=11
            for da in (pi*0.82,-pi*0.82): p.drawLine(b,QPointF(b.x()+L*cos(ang+da),b.y()+L*sin(ang+da)))
        if meta['kind']=='RECORDED':
            neg=meta['negative']; arrow(pts[neg],pts[pos]); p.setPen(QPen(text,1)); p.setFont(QFont('Arial',10,QFont.Bold)); p.drawText(int(pts[neg].x()-18),int(pts[neg].y()-11),'−'); p.drawText(int(pts[pos].x()-3),int(pts[pos].y()-11),'+')
        else:
            a,b=refs[self.lead]; ap,bp=pts[a],pts[b]; virtual=QPointF((ap.x()+bp.x())/2.0,(ap.y()+bp.y())/2.0)
            p.setPen(QPen(cyan,2,Qt.DashLine)); p.drawLine(ap,virtual); p.drawLine(bp,virtual); p.setBrush(QBrush(cyan)); p.drawEllipse(virtual,5,5); arrow(virtual,pts[pos])
            p.setPen(QPen(text,1)); p.setFont(QFont('Arial',9,QFont.Bold)); p.drawText(int(pts[pos].x()-3),int(pts[pos].y()-11),'+'); p.setFont(QFont('Arial',8)); p.drawText(int(virtual.x()+8),int(virtual.y()-5),'virtual − ref'); p.drawText(int(virtual.x()+8),int(virtual.y()+8),'avg of other 2 limbs')

class SixLeadExplorerPanel(QWidget):
    # OPL_6LEAD_POLISH_V11C_20260819
    def __init__(self,parent=None):
        super().__init__(parent); self.c=BLACK_OPAL; self.pp=get_plot_palette('dark'); self.t=np.array([]); self.fs=500.0; self.source_path=None; self.raw={}; self.filtered={}; self.window_start=0.0; self.window_s=5.0; self._build_ui()
    def _make_plot(self,title):
        p=pg.PlotWidget(); p.setBackground(self.pp['background']); p.showGrid(x=True,y=True,alpha=0.16); p.setLabel('bottom','Time',units='s'); p.setLabel('left','Amplitude',units='raw'); p.getViewBox().setMouseEnabled(x=True,y=True); p.getPlotItem().setTitle(title,color=self.c['gold'],size='10pt'); return p
    def _build_ui(self):
        root=QVBoxLayout(self); root.setContentsMargins(7,7,7,7); root.setSpacing(6)
        top=QHBoxLayout(); title=QLabel('6-Lead Explorer'); title.setStyleSheet(f"font-size:17px;font-weight:700;color:{self.c['gold']};"); top.addWidget(title); sub=QLabel('3 simultaneously recorded limb leads + 3 mathematically derived augmented limb leads'); sub.setStyleSheet(f"color:{self.c['text_secondary']};"); top.addWidget(sub); top.addStretch(1); self.load_btn=QPushButton('Load OPL 3-channel raw.csv…'); self.load_btn.setObjectName('primaryButton'); self.load_btn.clicked.connect(self.load_csv_dialog); top.addWidget(self.load_btn); root.addLayout(top)
        wiring=QLabel('NPG Lite 3-channel standard  |  RA → A0P + A1P   |   LA → A0N + A2P   |   LL → A1N + A2N   |   RL → REF'); wiring.setWordWrap(True); wiring.setStyleSheet(f"background:{self.c.get('surface_2','#111820')};color:{self.c['text']};border:1px solid {self.c['border']};padding:6px 8px;font-weight:600;"); root.addWidget(wiring)
        note=QLabel('OPL physiological display convention: ch1 = Lead I (LA−RA), ch2 = Lead II (LL−RA), ch3 = Lead III (LL−LA). aVR/aVL/aVF are calculated from the recorded limb leads; they are not extra acquired channels.'); note.setWordWrap(True); note.setStyleSheet(f"color:{self.c['text_secondary']};"); root.addWidget(note)
        controls=QHBoxLayout(); controls.addWidget(QLabel('Lead')); self.lead_box=QComboBox(); self.lead_box.addItems(LEADS); self.lead_box.currentTextChanged.connect(self._lead_changed); controls.addWidget(self.lead_box); controls.addSpacing(10); controls.addWidget(QLabel('Signal')); self.signal_box=QComboBox(); self.signal_box.addItems(['Filtered','Raw','Both']); self.signal_box.currentTextChanged.connect(self.redraw); controls.addWidget(self.signal_box); controls.addSpacing(10); controls.addWidget(QLabel('Window')); self.window_box=QComboBox(); self.window_box.addItems(['2 s','5 s','10 s']); self.window_box.setCurrentText('5 s'); self.window_box.currentTextChanged.connect(self._window_changed); controls.addWidget(self.window_box); self.prev_btn=QPushButton('◀'); self.prev_btn.clicked.connect(self.previous_window); controls.addWidget(self.prev_btn); self.next_btn=QPushButton('▶'); self.next_btn.clicked.connect(self.next_window); controls.addWidget(self.next_btn); self.reset_btn=QPushButton('Reset view'); self.reset_btn.clicked.connect(self.reset_view); controls.addWidget(self.reset_btn); controls.addSpacing(12); self.transform_box=QCheckBox('Show waveform derivation'); self.transform_box.stateChanged.connect(self._transform_changed); controls.addWidget(self.transform_box); controls.addStretch(1); self.window_label=QLabel('0.0–5.0 s'); self.window_label.setStyleSheet(f"color:{self.c['gold']};font-weight:700;"); controls.addWidget(self.window_label); root.addLayout(controls)
        split=QSplitter(Qt.Horizontal); left=QFrame(); left.setObjectName('contentFrame'); left.setMinimumWidth(330); left.setMaximumWidth(430); il=QVBoxLayout(left); il.setContentsMargins(9,9,9,9); il.setSpacing(6); self.lead_title=QLabel('Lead I'); self.lead_title.setStyleSheet(f"font-size:16px;font-weight:700;color:{self.c['gold']};"); il.addWidget(self.lead_title); self.kind_badge=QLabel('RECORDED'); self.kind_badge.setAlignment(Qt.AlignCenter); self.kind_badge.setFixedWidth(118); il.addWidget(self.kind_badge,0,Qt.AlignLeft); self.diagram=LeadDiagram(self.c); il.addWidget(self.diagram); self.info_text=QLabel(''); self.info_text.setWordWrap(True); self.info_text.setTextFormat(Qt.RichText); self.info_text.setStyleSheet(f"color:{self.c['text']};padding:4px 2px;"); il.addWidget(self.info_text); self.law_text=QLabel('<b>Einthoven:</b> II = I + III<br><b>Augmented leads:</b><br>aVR = −(I + II)/2<br>aVL = I − II/2<br>aVF = II − I/2'); self.law_text.setWordWrap(True); self.law_text.setStyleSheet(f"color:{self.c['gold']};background:{self.c.get('surface_2','#111820')};border:1px solid {self.c['border']};padding:7px;"); il.addWidget(self.law_text); il.addStretch(1); split.addWidget(left)
        right=QWidget(); rl=QVBoxLayout(right); rl.setContentsMargins(0,0,0,0); rl.setSpacing(5); self.main_plot=self._make_plot('ECG'); self.raw_curve=self.main_plot.plot([],[],pen=pg.mkPen(self.c['text_secondary'],width=1.0)); self.filtered_curve=self.main_plot.plot([],[],pen=pg.mkPen(self.c['gold'],width=1.6));
        for curve in (self.raw_curve,self.filtered_curve):
            try: curve.setClipToView(True); curve.setDownsampling(auto=True,method='peak')
            except Exception: pass
        rl.addWidget(self.main_plot,3); self.transform_frame=QFrame(); self.transform_frame.setObjectName('contentFrame'); tl=QVBoxLayout(self.transform_frame); tl.setContentsMargins(6,6,6,6); tl.setSpacing(3); self.transform_title=QLabel('Waveform derivation'); self.transform_title.setStyleSheet(f"color:{self.c['gold']};font-weight:700;"); tl.addWidget(self.transform_title); self.transform_plots=[]
        for _ in range(4):
            p=self._make_plot(''); p.setMinimumHeight(78); p.setMaximumHeight(130); self.transform_plots.append(p); tl.addWidget(p)
        for p in self.transform_plots: p.setXLink(self.main_plot)
        self.transform_frame.setMinimumHeight(350); self.transform_frame.setVisible(False); rl.addWidget(self.transform_frame,3); split.addWidget(right); split.setStretchFactor(0,0); split.setStretchFactor(1,1); split.setSizes([330,1150]); root.addWidget(split,1); self.status=QLabel('Load a simultaneous three-channel OPL recording.'); self.status.setStyleSheet(f"color:{self.c['cyan']};"); root.addWidget(self.status); self._lead_changed('Lead I')
    def load_csv_dialog(self):
        path,_=QFileDialog.getOpenFileName(self,'Load OPL three-channel raw.csv','','CSV files (*.csv);;All files (*)')
        if path:
            try: self.load_csv(path)
            except Exception as exc: self.status.setText(f'Load failed: {exc}')
    def load_csv(self,path):
        path=Path(path); sample=[]; time_us=[]; sample_time=[]; ch1=[]; ch2=[]; ch3=[]
        with path.open('r',newline='',encoding='utf-8-sig') as f:
            reader=csv.DictReader(f); required={'ch1','ch2','ch3'}
            if not required.issubset(set(reader.fieldnames or [])): raise ValueError('This file does not contain simultaneous ch1, ch2 and ch3.')
            for row in reader:
                try:
                    if row.get('ch1','')=='' or row.get('ch2','')=='' or row.get('ch3','')=='': continue
                    sample.append(int(float(row.get('sample',len(sample))))); time_us.append(float(row.get('time_us','nan'))); sample_time.append(float(row.get('sample_time_s','nan'))); ch1.append(float(row['ch1'])); ch2.append(float(row['ch2'])); ch3.append(float(row['ch3']))
                except Exception: continue
        if len(ch1)<100: raise ValueError('Not enough valid three-channel samples.')
        sample=np.asarray(sample,dtype=float); time_us=np.asarray(time_us,dtype=float); sample_time=np.asarray(sample_time,dtype=float)
        if np.isfinite(sample_time).sum()>len(sample_time)*0.9: t=sample_time-sample_time[0]
        elif np.isfinite(time_us).sum()>len(time_us)*0.9: t=(time_us-time_us[0])/1e6
        else: t=(sample-sample[0])/500.0
        dt=np.diff(t); good_dt=dt[(dt>0)&np.isfinite(dt)]; self.fs=1.0/float(np.median(good_dt)) if good_dt.size else 500.0
        I=np.asarray(ch1,dtype=float); II=np.asarray(ch2,dtype=float); III=np.asarray(ch3,dtype=float); If=_safe_filter(I,self.fs); IIf=_safe_filter(II,self.fs); IIIf=_safe_filter(III,self.fs); self.t=t; self.source_path=path; self.raw=self._build_six(I,II,III); self.filtered=self._build_six(If,IIf,IIIf); self.window_start=0.0; self.status.setText(f'{path.name} | {len(t)} samples | {self.fs:.3f} Hz | I/II/III recorded; aVR/aVL/aVF derived'); self.redraw()
    @staticmethod
    def _build_six(I,II,III): return {'Lead I':I,'Lead II':II,'Lead III':III,'aVR':-(I+II)/2.0,'aVL':I-II/2.0,'aVF':II-I/2.0}
    def _window_changed(self,text):
        try: self.window_s=float(text.split()[0])
        except Exception: self.window_s=5.0
        self.window_start=min(self.window_start,max(0.0,float(self.t[-1])-self.window_s) if len(self.t) else 0.0); self.redraw()
    def previous_window(self): self.window_start=max(0.0,self.window_start-self.window_s); self.redraw()
    def next_window(self):
        if len(self.t): self.window_start=min(max(0.0,float(self.t[-1])-self.window_s),self.window_start+self.window_s)
        self.redraw()
    def reset_view(self): self.window_start=0.0; self.redraw()
    def _lead_changed(self,lead):
        meta=LEAD_META[lead]; self.diagram.set_lead(lead); self.lead_title.setText(lead); derived=meta['kind']=='DERIVED'; self.kind_badge.setText(meta['kind']); self.kind_badge.setStyleSheet(f"background:{self.c['gold'] if derived else self.c['cyan']};color:{self.c.get('background','#0B0F14')};padding:3px 7px;border-radius:3px;font-weight:700;"); ref_label='Virtual negative reference' if derived else 'Negative electrode'; self.info_text.setText(f"<b>Axis:</b> {meta['axis']}<br><b>Physiological lead:</b> {meta['phys']}<br><b>Positive / exploring electrode:</b> {meta['positive']}<br><b>{ref_label}:</b> {meta['negative']}<br><b>OPL source:</b> {meta['source']}<br><b>Equation:</b> {meta['formula']}"); self.transform_box.setEnabled(derived);
        if not derived: self.transform_box.setChecked(False)
        self.redraw()
    def _transform_changed(self,state):
        lead=self.lead_box.currentText()
        visible=bool(state) and LEAD_META[lead]['kind']=='DERIVED'
        self.transform_frame.setVisible(visible)
        if visible:
            self.transform_title.setText(
                f"Waveform derivation — {LEAD_META[lead]['formula']}"
            )
        self.redraw()
    def _window_slice(self):
        if len(self.t)<2: return slice(0,0),np.array([])
        s=float(self.window_start); e=min(s+self.window_s,float(self.t[-1])); i0=int(np.searchsorted(self.t,s,side='left')); i1=int(np.searchsorted(self.t,e,side='right')); i0=max(0,min(i0,len(self.t)-1)); i1=max(i0+1,min(i1,len(self.t))); return slice(i0,i1),self.t[i0:i1]
    def redraw(self):
        lead=self.lead_box.currentText(); mode=self.signal_box.currentText()
        if lead not in self.raw or len(self.t)<2:
            self.raw_curve.setData([],[]); self.filtered_curve.setData([],[]); return
        sl,tx=self._window_slice(); raw_y=np.asarray(self.raw[lead][sl],dtype=float); filt_y=np.asarray(self.filtered[lead][sl],dtype=float)
        if mode=='Raw': self.raw_curve.setData(tx,raw_y); self.filtered_curve.setData([],[]); scale_y=raw_y
        elif mode=='Both': self.raw_curve.setData(tx,raw_y); self.filtered_curve.setData(tx,filt_y); scale_y=filt_y
        else: self.raw_curve.setData([],[]); self.filtered_curve.setData(tx,filt_y); scale_y=filt_y
        s=float(tx[0]); e=float(tx[-1]); self.window_label.setText(f'{s:.1f}–{e:.1f} s'); self.main_plot.setXRange(s,e,padding=0); finite=scale_y[np.isfinite(scale_y)]
        if finite.size:
            lo=float(np.nanpercentile(finite,1)); hi=float(np.nanpercentile(finite,99)); sp=max(hi-lo,1.0); self.main_plot.setYRange(lo-0.30*sp,hi+0.30*sp,padding=0)
        kind=LEAD_META[lead]['kind'].lower(); self.main_plot.getPlotItem().setTitle(f'{lead} | {kind} | {mode.lower()} ECG | {s:.1f}–{e:.1f} s',color=self.c['gold'],size='10pt')
        if self.transform_frame.isVisible(): self._draw_transform(lead,sl,tx,mode)
    def _draw_transform_trace(self,p,tx,y,title,pen):
        p.clear(); p.plot(tx,y,pen=pen); p.getPlotItem().setTitle(title,color=self.c['text_secondary'],size='9pt'); p.setXRange(float(tx[0]),float(tx[-1]),padding=0); finite=y[np.isfinite(y)]
        if finite.size:
            lo=float(np.nanpercentile(finite,1)); hi=float(np.nanpercentile(finite,99)); sp=max(hi-lo,1.0); p.setYRange(lo-0.18*sp,hi+0.18*sp,padding=0)
    def _draw_transform(self,lead,sl,tx,mode):
        src=self.raw if mode=='Raw' else self.filtered
        I=np.asarray(src['Lead I'][sl],dtype=float)
        II=np.asarray(src['Lead II'][sl],dtype=float)

        lead_i_pen=pg.mkPen(self.c['emerald'],width=1.2)
        lead_ii_pen=pg.mkPen(self.c['cyan'],width=1.2)
        helper_pen=pg.mkPen(self.c['text_secondary'],width=1.1)
        gold_pen=pg.mkPen(self.c['gold'],width=1.7)

        if lead=='aVR':
            rows=[
                (I,'1. Lead I',lead_i_pen),
                (II,'2. Lead II',lead_ii_pen),
                (I+II,'3. I + II',helper_pen),
                (-(I+II)/2.0,'4. aVR = −(I + II)/2',gold_pen),
            ]
        elif lead=='aVL':
            rows=[
                (I,'1. Lead I',lead_i_pen),
                (II,'2. Lead II',lead_ii_pen),
                (II/2.0,'3. II / 2',helper_pen),
                (I-II/2.0,'4. aVL = I − II/2',gold_pen),
            ]
        elif lead=='aVF':
            rows=[
                (II,'1. Lead II',lead_ii_pen),
                (I,'2. Lead I',lead_i_pen),
                (I/2.0,'3. I / 2',helper_pen),
                (II-I/2.0,'4. aVF = II − I/2',gold_pen),
            ]
        else:
            rows=[]

        for i,p in enumerate(self.transform_plots):
            if i<len(rows):
                y,title,pen=rows[i]
                self._draw_transform_trace(p,tx,y,title,pen)
            else:
                p.clear()
