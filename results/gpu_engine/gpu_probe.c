// Runs a model on the phone's GPU or CPU outside the app, over prepared
// pictures, and keeps every output. A command-line tool in /data/local/tmp:
// nothing is installed. It loads the app's own LiteRT libraries and sets the
// options of GpuDelegateOptionsV2.liteRtDefaults, as the app does.
//
//   gpu_probe <model> <fp16|fp16fast|fp32|cpu> <inputs.f16> <count> <out.f32|->
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { IN = 3 * 416 * 288, OUT = 29 * 2457 };

typedef struct {
  int32_t precision_loss, preference, priority1, priority2, priority3;
  int64_t flags;
  int32_t max_partitions;
  uint8_t tail[256];
} GpuOptions;
typedef struct {
  int32_t threads;
  uint8_t tail[252];
} CpuOptions;

static double now_ms(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}
static int by_value(const void *a, const void *b) {
  double x = *(const double *)a, y = *(const double *)b;
  return (x > y) - (x < y);
}
static void *need(void *lib, const char *name) {
  void *p = dlsym(lib, name);
  if (!p) { fprintf(stderr, "missing %s\n", name); exit(2); }
  return p;
}
#define FN(lib, ret, name, ...) ret (*name)(__VA_ARGS__) = need(lib, #name)

int main(int argc, char **argv) {
  if (argc < 6) return 1;
  const char *mode = argv[2];
  int count = atoi(argv[4]);
  void *lib = dlopen("libtensorflowlite_jni.so", RTLD_NOW);
  if (!lib) { fprintf(stderr, "%s\n", dlerror()); return 2; }
  FN(lib, void *, TfLiteModelCreateFromFile, const char *);
  FN(lib, void *, TfLiteInterpreterOptionsCreate, void);
  FN(lib, void, TfLiteInterpreterOptionsAddDelegate, void *, void *);
  FN(lib, void *, TfLiteInterpreterCreate, void *, void *);
  FN(lib, int, TfLiteInterpreterAllocateTensors, void *);
  FN(lib, void *, TfLiteInterpreterGetInputTensor, void *, int32_t);
  FN(lib, const void *, TfLiteInterpreterGetOutputTensor, void *, int32_t);
  FN(lib, int, TfLiteInterpreterInvoke, void *);
  FN(lib, int, TfLiteTensorCopyFromBuffer, void *, const void *, size_t);
  FN(lib, int, TfLiteTensorCopyToBuffer, const void *, void *, size_t);

  double start = now_ms();
  void *options = TfLiteInterpreterOptionsCreate(), *delegate;
  if (!strcmp(mode, "cpu")) {
    FN(lib, CpuOptions, TfLiteXNNPackDelegateOptionsDefault, void);
    FN(lib, void *, TfLiteXNNPackDelegateCreate, const CpuOptions *);
    CpuOptions o = TfLiteXNNPackDelegateOptionsDefault();
    o.threads = 4;
    delegate = TfLiteXNNPackDelegateCreate(&o);
  } else {
    void *gpu = dlopen("libtensorflowlite_gpu_jni.so", RTLD_NOW);
    if (!gpu) { fprintf(stderr, "%s\n", dlerror()); return 2; }
    FN(gpu, GpuOptions, TfLiteGpuDelegateOptionsV2Default, void);
    FN(gpu, void *, TfLiteGpuDelegateV2Create, const GpuOptions *);
    GpuOptions o = TfLiteGpuDelegateOptionsV2Default();
    o.preference = strcmp(mode, "fp16fast") ? 1 : 0;  // sustained speed, or one fast answer
    if (strncmp(mode, "fp16", 4) == 0) {
      o.precision_loss = 1;
      o.priority1 = 2;  // min latency
      o.priority2 = o.priority3 = 0;
    }
    o.flags |= 1 << 1;  // OpenCL only
    delegate = TfLiteGpuDelegateV2Create(&o);
  }
  void *model = TfLiteModelCreateFromFile(argv[1]);
  if (!model || !delegate) { fprintf(stderr, "no model or delegate\n"); return 3; }
  TfLiteInterpreterOptionsAddDelegate(options, delegate);
  void *net = TfLiteInterpreterCreate(model, options);
  if (!net || TfLiteInterpreterAllocateTensors(net)) { fprintf(stderr, "engine not created\n"); return 3; }
  printf("%s: opened in %.0f ms\n", mode, now_ms() - start);

  FILE *in = fopen(argv[3], "rb"), *out = strcmp(argv[5], "-") ? fopen(argv[5], "wb") : NULL;
  if (!in) return 4;
  __fp16 *half = malloc(IN * sizeof(__fp16));
  float *x = malloc(IN * 4), *y = malloc(OUT * 4);
  double *ms = malloc(count * sizeof(double));
  int done = 0;
  for (; done < count && fread(half, sizeof(__fp16), IN, in) == IN; done++) {
    for (int i = 0; i < IN; i++) x[i] = half[i];
    double t = now_ms();
    if (TfLiteTensorCopyFromBuffer(TfLiteInterpreterGetInputTensor(net, 0), x, IN * 4) ||
        TfLiteInterpreterInvoke(net) ||
        TfLiteTensorCopyToBuffer(TfLiteInterpreterGetOutputTensor(net, 0), y, OUT * 4)) {
      fprintf(stderr, "picture %d failed\n", done);
      return 5;
    }
    ms[done] = now_ms() - t;
    if (out) fwrite(y, 4, OUT, out);
  }
  if (out && fclose(out)) return 6;
  if (done < 3) return 7;
  double first = ms[0];
  qsort(ms + 1, done - 1, sizeof(double), by_value);
  printf("%s: %d pictures, first %.0f ms, then median %.1f, p10 %.1f, p90 %.1f ms\n", mode, done, first,
         ms[1 + (done - 1) / 2], ms[1 + (done - 1) / 10], ms[1 + (done - 1) * 9 / 10]);
  return 0;
}
