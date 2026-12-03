"""Reference OCR pipeline mirrored by OcrEngine.kt (no OpenCV)."""
import sys, numpy as np, onnxruntime as ort
from PIL import Image, ImageDraw, ImageFont
from collections import deque

def det_input(rgb):
    h, w = rgb.shape[:2]
    s = min(1.0, 960 / max(h, w))
    nh, nw = max(32, round(h * s / 32) * 32), max(32, round(w * s / 32) * 32)
    img = np.asarray(Image.fromarray(rgb).resize((nw, nh), Image.BILINEAR), np.float32)[:, :, ::-1] / 255.0
    img = (img - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    return img.transpose(2, 0, 1)[None].astype(np.float32), nw / w, nh / h

def boxes(prob, thresh=0.3, box_thresh=0.6, unclip=1.5, min_size=3):
    h, w = prob.shape; mask = prob > thresh; seen = np.zeros_like(mask); out = []
    for y0 in range(h):
        for x0 in range(w):
            if not mask[y0, x0] or seen[y0, x0]: continue
            q = deque([(y0, x0)]); seen[y0, x0] = True; xs=[]; ys=[]; total=0.0
            while q:
                y, x = q.popleft(); xs.append(x); ys.append(y); total += prob[y, x]
                for dy, dx in ((1,0),(-1,0),(0,1),(0,-1)):
                    ny, nx = y+dy, x+dx
                    if 0<=ny<h and 0<=nx<w and mask[ny,nx] and not seen[ny,nx]:
                        seen[ny,nx]=True; q.append((ny,nx))
            x1,x2,y1,y2 = min(xs),max(xs)+1,min(ys),max(ys)+1
            bw,bh = x2-x1, y2-y1
            if min(bw,bh) < min_size or total/len(xs) < box_thresh: continue
            d = bw*bh*unclip/(2*(bw+bh))
            out.append((max(0,x1-d),max(0,y1-d),min(w,x2+d),min(h,y2+d)))
    return out

def rec_input(crop):
    h, w = crop.shape[:2]; nw = max(8, min(3200, round(48 * w / h)))
    img = np.asarray(Image.fromarray(crop).resize((nw, 48), Image.BILINEAR), np.float32)[:, :, ::-1]
    img = (img / 255.0 - 0.5) / 0.5
    return img.transpose(2, 0, 1)[None].astype(np.float32)

def ctc(probs, chars):
    idx = probs.argmax(1); best = probs.max(1); text=[]; scores=[]; prev=-1
    for i,(k,p) in enumerate(zip(idx,best)):
        if k!=0 and k!=prev: text.append(chars[k]); scores.append(p)
        prev=k
    return "".join(text), (float(np.mean(scores)) if scores else 0.0)

def run(rgb, det, rec, chars):
    x, sx, sy = det_input(rgb)
    prob = det.run(None, {"x": x})[0][0, 0]
    lines=[]
    for (x1,y1,x2,y2) in boxes(prob):
        X1,Y1,X2,Y2 = int(x1/sx),int(y1/sy),int(np.ceil(x2/sx)),int(np.ceil(y2/sy))
        crop = rgb[Y1:Y2, X1:X2]
        if crop.shape[0] < 4 or crop.shape[1] < 4: continue
        t, s = ctc(rec.run(None, {"x": rec_input(crop)})[0][0], chars)
        if t.strip() and s >= 0.5: lines.append((Y1, X1, t, round(s,3)))
    return sorted(lines)

if __name__ == "__main__":
    chars = ["blank"] + open("out/cyrillic_dict.txt", encoding="utf-8").read().split("\n")[:-1] + [" "]
    det = ort.InferenceSession("out/PP-OCRv5_mobile_det.onnx"); rec = ort.InferenceSession("out/cyrillic_PP-OCRv5_mobile_rec.onnx")
    img = Image.new("RGB", (720, 1280), (200, 205, 210)); d = ImageDraw.Draw(img)
    f = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 64); f2 = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 44)
    d.rectangle((40, 200, 680, 330), fill=(20, 110, 60)); d.text((70, 230), "АПТЕКА 24", font=f, fill=(255, 255, 255))
    d.text((60, 480), "Дәріхана. Қош келдіңіз", font=f2, fill=(10, 10, 10))
    d.rectangle((250, 700, 470, 860), fill=(240, 200, 0)); d.text((300, 730), "32", font=ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 110), fill=(0, 0, 0))
    img.save("out/sample.jpg", quality=90)
    import time; t=time.time()
    print(run(np.asarray(img), det, rec, chars), round(time.time()-t,2), "s")
