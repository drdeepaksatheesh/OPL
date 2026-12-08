from __future__ import annotations
import numpy as np
from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QSizePolicy

GROUPS = {
    "Left heart": ("la","lv","aorta"),
    "Right heart": ("ra","rv","pa"),
    "Pulmonary circuit": ("pa","pv","la"),
    "Venous return": ("svc","ivc","ra"),
    "All pressures": ("lv","rv","la","ra","aorta","pa","pv","svc","ivc"),
}
LABELS = {"lv":"LV","rv":"RV","la":"LA","ra":"RA","aorta":"Aorta","pa":"Pulmonary artery","pv":"Pulmonary veins","svc":"SVC","ivc":"IVC"}
COLOURS = {"lv":"#FF6B6B","rv":"#25D8FF","la":"#FF63CB","ra":"#50C878","aorta":"#F4A460","pa":"#5B8CFF","pv":"#E1849A","svc":"#7EA7FF","ivc":"#8CB7FF"}

def _interp(x, pts):
    pts=sorted((float(a),float(b)) for a,b in pts)
    xs=np.array([p[0] for p in pts]); ys=np.array([p[1] for p in pts]); out=np.empty_like(x)
    for i,v in enumerate(x):
        if v<=xs[0]: out[i]=ys[0]; continue
        if v>=xs[-1]: out[i]=ys[-1]; continue
        j=int(np.searchsorted(xs,v,side="right")-1); u=(v-xs[j])/max(xs[j+1]-xs[j],1e-9); s=u*u*(3-2*u)
        out[i]=ys[j]+(ys[j+1]-ys[j])*s
    return out

def _pf(timing,key,loc=0.0):
    ph=timing.phase_by_key(key); return (ph.start_ms+loc*(ph.end_ms-ph.start_ms))/timing.cycle_ms

def reference_pressure_curves(timing,n=800):
    x=np.linspace(0,1,n)
    re0=_pf(timing,"rapid_ejection",0); re45=_pf(timing,"rapid_ejection",.45); re90=_pf(timing,"rapid_ejection",.9)
    pro0=_pf(timing,"protodiastole",0); pro60=_pf(timing,"protodiastole",.6); ivr0=_pf(timing,"isovolumetric_relaxation",0)
    rf0=_pf(timing,"rapid_filling",0); rf55=_pf(timing,"rapid_filling",.55); dia0=_pf(timing,"diastasis",0)
    at0=_pf(timing,"atrial_systole",0); at55=_pf(timing,"atrial_systole",.55); at90=_pf(timing,"atrial_systole",.9)
    lv=_interp(x,[(0,12),(.45*re0,45),(re0,82),(re45,120),(re90,112),(pro60,96),(ivr0,82),(rf0,10),(rf55,5),(dia0,6),(at0,7),(at55,11),(1,12)])
    rv=_interp(x,[(0,5),(.45*re0,14),(re0,18),(re45,25),(re90,23),(pro60,18),(ivr0,11),(rf0,4),(rf55,2),(dia0,2.5),(at0,3),(at55,5),(1,5)])
    ao=_interp(x,[(0,80),(re0,82),(re45,120),(re90,112),(pro0,104),(max(pro0,ivr0-.012),96),(ivr0,100),(min(1,ivr0+.018),94),(rf0,90),(dia0,86),(at0,82),(1,80)])
    pa=_interp(x,[(0,10),(re0,11),(re45,25),(re90,23),(pro0,20),(ivr0,16),(min(1,ivr0+.018),15),(rf0,14),(dia0,12),(at0,11),(1,10)])
    la=_interp(x,[(0,8),(min(re0*.35,.035),10),(re0,6),(re45,5),(pro0,8),(ivr0,11),(rf0,10),(rf55,5),(dia0,6),(at0,7),(at55,12),(at90,9),(1,8)])
    ra=_interp(x,[(0,5),(min(re0*.35,.035),7),(re0,4),(re45,2.5),(pro0,4.5),(ivr0,7),(rf0,6.5),(rf55,2.5),(dia0,3),(at0,4),(at55,8),(at90,6),(1,5)])
    pv=8+0.38*(la-np.mean(la)); svc=4.5+0.48*(ra-np.mean(ra)); ivc=5+0.42*(ra-np.mean(ra))
    return {"fraction":x,"lv":lv,"rv":rv,"la":la,"ra":ra,"aorta":ao,"pa":pa,"pv":pv,"svc":svc,"ivc":ivc}

class HemodynamicsPressureCanvas(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent); self.timing=None; self.phase=0.0; self.group_name="Left heart"; self.curves=None
        self.setMinimumHeight(160); self.setMaximumHeight(220); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    def set_group(self,name):
        if name in GROUPS: self.group_name=name; self.update()
    def set_cycle(self,timing,phase):
        changed=self.timing is None or abs(self.timing.cycle_ms-timing.cycle_ms)>.5 or abs(self.timing.systole_ms-timing.systole_ms)>.5
        self.timing=timing; self.phase=float(phase)%1
        if changed or self.curves is None: self.curves=reference_pressure_curves(timing)
        self.update()
    def yrange(self):
        if self.group_name in ("Left heart","All pressures"): return 0,140
        if self.group_name in ("Right heart","Pulmonary circuit"): return 0,35
        return 0,12
    def paintEvent(self,event):
        p=QPainter(self); p.fillRect(self.rect(),QColor("#030406")); r=self.rect().adjusted(42,8,-8,-22)
        p.setPen(QPen(QColor("#2A303A"),1))
        for i in range(5):
            y=r.top()+i*r.height()/4; p.drawLine(r.left(),int(y),r.right(),int(y))
        for i in range(9):
            xx=r.left()+i*r.width()/8; p.drawLine(int(xx),r.top(),int(xx),r.bottom())
        lo,hi=self.yrange(); p.setPen(QColor("#8F96A6")); p.drawText(4,r.top()+5,str(int(hi))); p.drawText(4,r.bottom(),str(int(lo))); p.drawText(4,r.bottom()+17,"mmHg")
        if self.curves is None: return
        fx=self.curves["fraction"]
        for key in GROUPS[self.group_name]:
            path=QPainterPath()
            for i,(f,v) in enumerate(zip(fx,self.curves[key])):
                xx=r.left()+f*r.width(); yy=r.bottom()-(v-lo)/max(hi-lo,1e-9)*r.height()
                path.moveTo(xx,yy) if i==0 else path.lineTo(xx,yy)
            p.setPen(QPen(QColor(COLOURS[key]),1.8)); p.drawPath(path)
        cx=r.left()+self.phase*r.width(); p.setPen(QPen(QColor("#D4AF37"),2)); p.drawLine(int(cx),r.top(),int(cx),r.bottom())
        if self.timing is not None:
            ph,_=self.timing.phase_at_fraction(self.phase); p.setPen(QColor("#C6CBD5")); p.drawText(QRectF(r.left(),r.bottom()+2,r.width(),18),Qt.AlignCenter,f"{ph.name} • {self.phase*100:.1f}%")

class HemodynamicsPressureWidget(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent); root=QVBoxLayout(self); root.setContentsMargins(4,2,4,2); root.setSpacing(2)
        h=QHBoxLayout(); t=QLabel("Reference pressures"); t.setStyleSheet("font-weight:700; color:#D4AF37;"); h.addWidget(t)
        n=QLabel("normal-adult teaching model • synchronized to cycle • not measured from ECG"); n.setStyleSheet("color:#8F96A6;"); h.addWidget(n,1)
        self.combo=QComboBox(); self.combo.addItems(list(GROUPS)); h.addWidget(self.combo); root.addLayout(h)
        self.legend=QLabel(); self.legend.setStyleSheet("color:#C6CBD5;"); root.addWidget(self.legend)
        self.canvas=HemodynamicsPressureCanvas(); root.addWidget(self.canvas)
        self.combo.currentTextChanged.connect(self._group); self._group(self.combo.currentText())
    def _group(self,name):
        self.canvas.set_group(name); self.legend.setText("  •  ".join(f'<span style="color:{COLOURS[k]};"><b>{LABELS[k]}</b></span>' for k in GROUPS[name]))
    def set_cycle(self,timing,phase): self.canvas.set_cycle(timing,phase)
