"""Export the ROD YOLO11n checkpoint to TFLite at a given input size (LiteRT path, Linux only).

Ultralytics 8.4.175 converts through litert_torch, which keeps the NCHW float32
input of the app's current model. ``--int8`` makes static INT8 (int8 weights and
activations), calibrated on the validation split of ``--data`` (never test).

Runs in WSL:
    ~/rodexport/bin/python export_tflite.py --weights rod.pt --imgsz 416 [--int8 --data rod_wsl.yaml]
    ~/rodexport/bin/python export_tflite.py --weights rod.pt --imgsz 416 256 ...   # height width

A rectangular input (height width, multiples of 32) fits the app's portrait
frame: 720x1280 letterboxed into 416x416 fills only 234x416, the rest is
padding; 256 wide x 416 high keeps the same pixels at 62 % of the work.
"""
import argparse

from ultralytics import YOLO


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--weights", required=True)
    parser.add_argument("--imgsz", type=int, nargs="+", required=True, help="side, or height width")
    parser.add_argument("--int8", action="store_true")
    parser.add_argument("--data", help="dataset yaml for INT8 calibration (its val split)")
    parser.add_argument("--fraction", type=float, default=0.15, help="share of the val split used for calibration")
    args = parser.parse_args()
    if len(args.imgsz) > 2:
        parser.error("--imgsz takes a side or height width")
    imgsz = args.imgsz[0] if len(args.imgsz) == 1 else list(args.imgsz)
    kwargs = dict(format="tflite", imgsz=imgsz, batch=1)
    if args.int8:
        kwargs.update(quantize=8, data=args.data, fraction=args.fraction)
    print(YOLO(args.weights).export(**kwargs))


if __name__ == "__main__":
    main()
