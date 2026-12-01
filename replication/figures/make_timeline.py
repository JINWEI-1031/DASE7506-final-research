from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

base=Path(__file__).resolve().parent
out=base if base.name=='figures' else base/'figures'
out.mkdir(exist_ok=True)
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10})
fig,axes=plt.subplots(2,1,figsize=(11.4,3.3),sharex=True)
blue='#1b608a';green='#218061';gray='#526273';red='#ae4343'
for ax,end,label in zip(axes,[7,18],['Tight window: advance adds a completion','Long window: fallback already suffices']):
 ax.set_xlim(-.5,19);ax.set_ylim(-.6,1.3);ax.set_yticks([])
 for side in ('left','right','top'):ax.spines[side].set_visible(False)
 ax.spines['bottom'].set_color('#b3bdc5');ax.tick_params(axis='x',length=3)
 ax.axvspan(0,end,color='#eaf1f6',zorder=0)
 ax.plot([3,7],[.5,.5],lw=9,color=blue,solid_capstyle='butt')
 ax.text(5,.77,'Advance: work 3–7',ha='center',color=blue,fontsize=10)
 for t,text,dy in [(1,'Quote',-.22),(3,'Notice',-.22),(end,'Deadline',-.22)]:
  ax.plot(t,0,'o',color=gray,ms=4);ax.text(t,dy,text,ha='center',va='top',fontsize=9,color=gray)
 ax.plot(11,0,'o',color=green if end==18 else red,ms=4)
 if end==18:
  ax.plot([11,15],[.5,.5],lw=9,color=green,solid_capstyle='butt')
  ax.text(13,.77,'Fallback: work 11–15',ha='center',color=green,fontsize=10)
  ax.text(11,-.22,'Fallback',ha='center',va='top',fontsize=9,color=gray)
 else:ax.text(11,.27,'Fallback at 11: too late',ha='left',color=red,fontsize=10)
 ax.set_title(label,loc='left',fontsize=11,fontweight='bold',color='#173855',pad=6)
axes[-1].set_xticks([0,1,3,7,11,15,18]);axes[-1].set_xlabel('Contract tick (illustrative B01 timing; not host milliseconds)',fontsize=10)
fig.tight_layout(h_pad=1.5)
fig.savefig(out/'contract_timeline.png',dpi=180,bbox_inches='tight',facecolor='white')
