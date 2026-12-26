"""Plot audited RSS and FD values directly from a terminal normal soak."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

parser = argparse.ArgumentParser()
parser.add_argument("report", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
evidence = json.loads(args.report.read_text())
rows = evidence["samples"]
assert len(rows) > 20
time = [s["seconds"]/60 for s in rows]
lobby = [s["resources"]["lobby"] for s in rows]
warm = next((i for i, value in enumerate(time) if value >= 15), None)
assert warm is not None

fig, axs = plt.subplots(2,1,figsize=(10.8,6.5),sharex=True,
                       gridspec_kw={"height_ratios":[1.35,1]})
fig.suptitle("ArenaServer normal soak resource measurements", x=.11, y=.982,
             ha="left", color="#162a35", fontsize=15, fontweight="bold")
fig.text(.11,.935,
         f"Source {evidence.get('commit','')[:12]}   •   {evidence['completed_matches']:,} completed matches"
         f"   •   {time[-1]:.1f} minutes observed",
         ha="left", color="#465660", fontsize=9)
fig.subplots_adjust(left=.11, right=.945, top=.88, bottom=.13, hspace=.34)
palette=("#126783","#c05d2a","#7668a6")
for ax in axs:
    ax.set_xlim(0, time[-1])
    ax.axvspan(0,15,color="#e7f0f1",alpha=.9,linewidth=0)
    ax.axvline(15,color="#6d858a",ls="--",linewidth=1)
    ax.grid(axis="y",color="#dde5e8",linewidth=.75)
    ax.set_axisbelow(True)
    ax.spines[["top","right"]].set_visible(False)
    ax.spines[["left","bottom"]].set_color("#aeb9bf")
    ax.tick_params(colors="#3c4f59", labelsize=9)
items=(("rss_kib","Total RSS"),("rss_anon_kib","Anonymous RSS"),("rss_file_kib","File-backed RSS"))
for (field,label), color in zip(items,palette):
    values=[(row[field]-lobby[warm][field])/1024 for row in lobby]
    is_total = field == "rss_kib"
    axs[0].plot(time,values,label=label,color=color,linewidth=1.35 if is_total else 1.8,
                linestyle="--" if is_total else "-",zorder=4 if is_total else 3)
axs[0].set_ylabel("Lobby change (MiB)",color="#3c4f59",fontsize=10)
axs[0].axhline(0,color="#aeb9bf",linewidth=.7)
axs[0].legend(loc="upper left", bbox_to_anchor=(0.17,1.03), ncols=3,
              frameon=False, fontsize=9)
axs[0].text(1.3,.94,"Warm-up", transform=axs[0].get_xaxis_transform(), color="#536a72", fontsize=9)
for label, color in zip(("lobby","room-a","room-b"),palette):
    axs[1].plot(time,[s["resources"][label]["fd"] for s in rows],color=color,label=label,linewidth=1.15)
axs[1].set_ylabel("Open descriptors",color="#3c4f59",fontsize=10)
axs[1].legend(loc="lower right",ncols=3,frameon=False,fontsize=9)
axs[1].set_xlabel("Monotonic elapsed time (minutes)",color="#3c4f59",fontsize=10)
fig.text(.11,.038,"RSS change is measured relative to the first recorded sample at or after 15 minutes.",
         fontsize=8.4,color="#465660")
args.output.parent.mkdir(exist_ok=True,parents=True)
fig.savefig(args.output,dpi=170,facecolor="white")
print(args.output)
