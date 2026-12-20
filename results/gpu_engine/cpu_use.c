// CPU time of every thread on the phone over N seconds, from /proc.
//   cpu_use <seconds> [lines]
#include <ctype.h>
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct { int pid, tid, cpu; long user, sys; char name[32]; } Row;
enum { MAX = 30000 };
static Row a[MAX], b[MAX];

static int scan(Row *r) {
  int n = 0;
  DIR *proc = opendir("/proc");
  for (struct dirent *p; proc && (p = readdir(proc));) {
    if (!isdigit(p->d_name[0])) continue;
    char path[128];
    snprintf(path, sizeof path, "/proc/%s/task", p->d_name);
    DIR *tasks = opendir(path);
    for (struct dirent *t; tasks && (t = readdir(tasks));) {
      if (!isdigit(t->d_name[0]) || n == MAX) continue;
      snprintf(path, sizeof path, "/proc/%s/task/%s/stat", p->d_name, t->d_name);
      FILE *f = fopen(path, "r");
      if (!f) continue;
      char line[1024];
      size_t len = fread(line, 1, sizeof line - 1, f);
      fclose(f);
      line[len] = 0;
      char *open = strchr(line, '('), *close = strrchr(line, ')');
      if (!open || !close) continue;
      Row *x = &r[n++];
      x->pid = atoi(p->d_name), x->tid = atoi(t->d_name), x->cpu = -1;
      snprintf(x->name, sizeof x->name, "%.*s", (int)(close - open - 1), open + 1);
      int field = 3;
      for (char *w = strtok(close + 2, " "); w; w = strtok(NULL, " "), field++) {
        if (field == 14) x->user = atol(w);
        if (field == 15) x->sys = atol(w);
        if (field == 39) x->cpu = atoi(w);
      }
    }
    if (tasks) closedir(tasks);
  }
  if (proc) closedir(proc);
  return n;
}
static int by_tid(const void *p, const void *q) { return ((const Row *)p)->tid - ((const Row *)q)->tid; }
static int by_use(const void *p, const void *q) {
  const Row *x = p, *y = q;
  long u = x->user + x->sys, v = y->user + y->sys;
  return (v > u) - (v < u);
}
static void cores(long c[9][8]) {
  FILE *f = fopen("/proc/stat", "r");
  char line[512];
  for (int i = 0; f && i < 9 && fgets(line, sizeof line, f); i++)
    sscanf(line, "%*s %ld %ld %ld %ld %ld %ld %ld %ld", &c[i][0], &c[i][1], &c[i][2], &c[i][3], &c[i][4], &c[i][5], &c[i][6],
           &c[i][7]);
  if (f) fclose(f);
}
static void owner(int pid, char *out, size_t size) {
  char path[64];
  snprintf(path, sizeof path, "/proc/%d/cmdline", pid);
  FILE *f = fopen(path, "r");
  size_t n = f ? fread(out, 1, size - 1, f) : 0;
  out[n] = 0;
  if (f) fclose(f);
}

int main(int argc, char **argv) {
  int seconds = argc > 1 ? atoi(argv[1]) : 10, lines = argc > 2 ? atoi(argv[2]) : 40;
  long c0[9][8] = {0}, c1[9][8] = {0};
  int n = scan(a);
  cores(c0);
  sleep(seconds);
  cores(c1);
  int m = scan(b);
  qsort(a, n, sizeof(Row), by_tid);
  double total = 0;
  for (int k = 0; k < 8; k++) total += c1[0][k] - c0[0][k];
  double one = total / 8;  // ticks of one core
  printf("phone, %% of one core: user %.0f nice %.0f sys %.0f idle %.0f irq %.0f softirq %.0f\nbusy:", 100 * (c1[0][0] - c0[0][0]) / one,
         100 * (c1[0][1] - c0[0][1]) / one, 100 * (c1[0][2] - c0[0][2]) / one, 100 * (c1[0][3] + c1[0][4] - c0[0][3] - c0[0][4]) / one,
         100 * (c1[0][5] - c0[0][5]) / one, 100 * (c1[0][6] - c0[0][6]) / one);
  for (int i = 1; i < 9; i++) {
    double all = 0;
    for (int k = 0; k < 8; k++) all += c1[i][k] - c0[i][k];
    printf(" core%d %.0f%%", i - 1, all ? 100 - 100 * (c1[i][3] + c1[i][4] - c0[i][3] - c0[i][4]) / all : 0);
  }
  printf("\n-- threads\n");
  for (int i = 0; i < m; i++) {
    Row *old = bsearch(&b[i], a, n, sizeof(Row), by_tid);
    if (old) b[i].user -= old->user, b[i].sys -= old->sys;
  }
  qsort(b, m, sizeof(Row), by_use);
  for (int i = 0; i < m && i < lines; i++) {
    char who[80];
    owner(b[i].pid, who, sizeof who);
    printf("%5.0f%% (user %.0f, sys %.0f) core %d  %-18s %s [%d]\n", 100 * (b[i].user + b[i].sys) / one, 100 * b[i].user / one,
           100 * b[i].sys / one, b[i].cpu, b[i].name, who, b[i].pid);
  }
  return 0;
}
