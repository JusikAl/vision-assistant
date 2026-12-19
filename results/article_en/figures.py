"""English versions of Fig. 1 (redrawn) and Fig. 2 (from tool/quality/test_final.json)."""
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle

HERE = Path(__file__).resolve().parent
plt.rcParams['font.family'] = 'Times New Roman'


def fig1():
    W, H = 706, 938  # coordinates of the Russian picture
    fig = plt.figure(figsize=(W / 220, H / 220), dpi=440)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)
    ax.axis('off')
    size = 24 * 72 / 220
    ax.add_patch(Rectangle((9, 13), 323, 910, fill=False, ls=(0, (4, 3)), lw=.6, ec='#333'))
    ax.text(21, 35, 'Smartphone, offline', style='italic', size=size, va='center')

    def box(x0, y0, x1, y1, head, sub, safe=False):
        ax.add_patch(FancyBboxPatch((x0 + 6, y0 + 6), x1 - x0 - 12, y1 - y0 - 12,
                                    boxstyle='round,pad=6,rounding_size=7', fc='#e8f0fc' if safe else 'white',
                                    ec='black', lw=1.1 if safe else .65, zorder=2))
        c, m = (x0 + x1) / 2, (y0 + y1) / 2
        ax.text(c, m - 17, head, weight='bold', size=size, ha='center', va='center', zorder=3)
        ax.text(c, m + 18, sub, size=size, ha='center', va='center', zorder=3)

    box(25, 65, 298, 153, 'Camera', 'NV21 frames')
    box(25, 212, 298, 300, 'YOLO11n, TFLite', '320 px, 25 classes')
    box(25, 359, 298, 447, 'Safety loop', '2 frames, P0–P3', safe=True)
    box(25, 506, 298, 594, 'Speech and vibration', 'common queue')
    box(25, 653, 155, 746, 'Voice', 'Vosk')
    box(168, 653, 298, 746, 'OCR', 'PaddleOCR')
    box(25, 809, 298, 901, 'Navigation', 'GPS, compass')
    box(361, 65, 680, 153, 'Detector and depth', 'server: 640 px, DA V2')
    box(399, 212, 680, 300, 'Qwen3-VL 2B', 'server, backup')
    box(399, 359, 680, 447, 'Claude API', 'cloud, primary')
    box(361, 506, 680, 594, 'Answer filter', 'no movement instructions')
    box(361, 809, 680, 901, '2GIS API', 'cloud: places, route')

    def arrow(*pts):
        if len(pts) > 2:
            ax.plot(*zip(*pts[:-1]), color='black', lw=.65, zorder=1, solid_joinstyle='miter')
        ax.annotate('', pts[-1], pts[-2], zorder=1,
                    arrowprops=dict(arrowstyle='-|>,head_width=.13,head_length=.28', color='black', lw=.65,
                                    shrinkA=0, shrinkB=0, mutation_scale=10))

    for y in (153, 300, 447):
        arrow((161, y), (161, y + 59))
    arrow((298, 99), (361, 99))
    arrow((380, 153), (380, 393), (298, 393))
    arrow((680, 256), (693, 256), (693, 540), (680, 540))
    arrow((539, 447), (539, 506))
    arrow((361, 556), (298, 556))
    arrow((90, 653), (90, 594))
    arrow((233, 653), (233, 594))
    arrow((298, 834), (315, 834), (315, 573), (298, 573))
    arrow((361, 872), (298, 872))
    white = dict(fc='white', ec='none', pad=.4)
    for x, y, t, r in ((330, 82, 'frames', 0), (362, 273, 'distances', 90), (329, 538, 'description', 0),
                       (334, 855, 'route', 0)):
        ax.text(x, y, t, style='italic', size=size, ha='center', va='center', rotation=r, bbox=white, zorder=4)
    fig.savefig(HERE / 'fig1_en.png')
    plt.close(fig)


def fig2():
    data = json.loads((HERE.parents[1] / 'tool/quality/test_final.json').read_text(encoding='utf-8'))['curves']['Person']
    curve = sorted((r for r in data if .0999 <= r['threshold'] <= .7001), key=lambda r: r['threshold'])
    assert len(curve) == 13
    t = [r['threshold'] for r in curve]
    fig, ax = plt.subplots(figsize=(3.198, 3.198 / 1.6505), dpi=440)
    for key, name, color, mark in (('precision', 'Precision', '#8c8c8c', 's'), ('f2', 'F2 score', '#c0392b', 'o'),
                                   ('recall', 'Recall', '#1f5fb8', '^')):
        ax.plot(t, [r[key] for r in curve], color=color, marker=mark, ms=3.8, lw=1.4, label=name)
    ax.axvline(.15, ymax=.985, color='black', ls=(0, (4, 2.5)), lw=.9)
    ax.text(.162, .065, 'selected by F2', style='italic', size=8)
    ax.set(xlim=(.08, .72), ylim=(0, 1.04), xlabel='Confidence threshold', ylabel='Metric value')
    ticks = [.1, .2, .3, .4, .5, .6, .7]
    ax.set_xticks(ticks, [f'{v:.2f}' for v in ticks])
    ax.set_yticks([0, .25, .5, .75, 1], ['0', '0.25', '0.50', '0.75', '1.00'])
    ax.tick_params(labelsize=8)
    ax.xaxis.label.set_size(8.5)
    ax.yaxis.label.set_size(8.5)
    ax.grid(axis='y', color='#e0e0e0', lw=.6)
    ax.set_axisbelow(True)
    ax.spines[['top', 'right']].set_visible(False)
    ax.legend(frameon=False, fontsize=8, loc='lower right', labelspacing=.45, borderaxespad=.2)
    fig.tight_layout(pad=.25)
    fig.savefig(HERE / 'fig2_en.png')
    plt.close(fig)


if __name__ == '__main__':
    fig1()
    fig2()
