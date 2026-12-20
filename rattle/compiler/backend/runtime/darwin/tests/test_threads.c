// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

// Tests of threads.c, and of the twins (twins.S) of the A64 routines that
// compiler/backend/runtime/src/macos_arm64/ writes, run against threads.c and shim.c.
//
//   test_threads            all tests; the ones that must crash or exit run in child processes
//   test_threads --dump     prints each twin's words, for compare_words.py
//   test_threads --child X  one child test (used by the tests themselves)
//   test_threads --only G   one group: pages, wait_alone, wake_all_and_one, races, routines,
//                           spawn or children
//
// Every wait has a timeout and every child a deadline, so a lost wakeup fails instead of hanging.

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "../shim.h"
#include "../threads.h"

extern char **environ;

// twins.S
extern char twin_start[], twin_start_head_end[], twin_start_end[];
extern char twin_spawn[], twin_spawn_end[];
extern char twin_getpid[], twin_getpid_end[], twin_close[], twin_close_end[];
extern char twin_write[], twin_write_end[], twin_copy_file_range[], twin_copy_file_range_end[];
extern char twin_map_pages[], twin_map_pages_end[], twin_unmap_pages[], twin_unmap_pages_end[];
extern char twin_wait[], twin_wait_end[], twin_wake[], twin_wake_end[];
extern char twin_report[], twin_report_end[], twin_remap_pages[], twin_remap_pages_end[];
extern char twin_panic[], twin_panic_end[], twin_overflow[], twin_overflow_end[];
extern char test_entry_code[];
extern uint64_t test_settings[], test_bounds[6], test_seen[4], test_pointer, test_pointee;
extern char test_first_local[], test_locals_start[], test_locals_end[], test_locals_align[];
extern char test_load_address[], test_pointers_start[], test_pointers_end[];
extern char test_main_code[] __asm("_test_main"), test_overflow_code[] __asm("_test_overflow");
void test_call(const void *routine, const uint64_t in[16], uint64_t out[17], const void *q_in,
               void *q_out);

enum { RESERVE = 0x19000, TABLES = 0x10000000 };

static int checks, failures;

#define CHECK(condition, ...)                                         \
  do {                                                                \
    checks++;                                                         \
    if (!(condition)) {                                               \
      failures++;                                                     \
      fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__);            \
      fprintf(stderr, __VA_ARGS__);                                   \
      fputc('\n', stderr);                                            \
    }                                                                 \
  } while (0)

static const char *self;

static double now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static uint32_t load(const uint32_t *word) { return __atomic_load_n(word, __ATOMIC_SEQ_CST); }

static void store(uint32_t *word, uint32_t value) {
  __atomic_store_n(word, value, __ATOMIC_SEQ_CST);
}

static uint64_t address(const void *p) { return (uint64_t)(uintptr_t)p; }

// Whether the page at `p` is mapped: msync fails with ENOMEM on an unmapped page.
static int is_mapped(const void *p) {
  return msync((void *)((uintptr_t)p & ~(uintptr_t)(RATTLE_DARWIN_PAGE - 1)), RATTLE_DARWIN_PAGE,
               MS_ASYNC) == 0;
}

// ---- Pages

static void test_pages(void) {
  uint64_t p = rattle_darwin_map_pages(0);
  CHECK(p && p % RATTLE_DARWIN_PAGE == 0, "map_pages(0) = %#llx", (unsigned long long)p);
  CHECK(rattle_darwin_unmap_pages(p, 1) == 0, "unmap of one byte of a page");
  CHECK(!is_mapped((void *)p), "the page is gone");

  uint64_t size = 3 * RATTLE_DARWIN_PAGE + 5;
  p = rattle_darwin_map_pages(size);
  CHECK(p != 0, "map_pages(3 pages + 5)");
  int zero = 1;
  for (uint64_t i = 0; i < size; i += 512) zero &= ((char *)p)[i] == 0;
  CHECK(zero, "fresh pages are zeros");
  memset((void *)p, 0x5a, size);
  CHECK(rattle_darwin_unmap_pages(p, size) == 0, "unmap");
  CHECK(!is_mapped((void *)(p + 3 * RATTLE_DARWIN_PAGE)), "the last page is gone too");
  CHECK(rattle_darwin_unmap_pages(p, 0) == 0, "a size of 0 does nothing");
  CHECK(rattle_darwin_unmap_pages(p + 8, 100) == -22, "an unaligned start is EINVAL (-22)");

  p = rattle_darwin_map_pages(1ull << 30);
  CHECK(p != 0, "1 GiB");
  ((char *)p)[(1 << 30) - 1] = 1;
  CHECK(rattle_darwin_unmap_pages(p, 1ull << 30) == 0, "unmap 1 GiB");
  CHECK(rattle_darwin_map_pages(1ull << 48) == 0, "2^48 bytes is refused with null");
  CHECK(rattle_darwin_map_pages(UINT64_MAX) == 0, "2^64 - 1 bytes is refused with null");
}

// ---- Wait and wake, from C

static void test_wait_alone(void) {
  uint32_t word = 7;
  double t = now();
  CHECK(rattle_darwin_wait(address(&word), 8, 0, 0) == 0, "a word that differs: no sleep");
  CHECK(rattle_darwin_wait(address(&word), 7 | (5ull << 32), 1, 0) == 0, "a zero timeout yields");
  CHECK(now() - t < 0.5, "neither slept (%.3f s)", now() - t);

  t = now();
  int64_t answer = rattle_darwin_wait(address(&word), 7, 1, 30 * 1000 * 1000);
  double waited = now() - t;
  CHECK(answer == -110, "a timeout answers -ETIMEDOUT (-110), not %lld", (long long)answer);
  CHECK(waited >= 0.025 && waited < 2, "slept about 30 ms: %.3f s", waited);

  // Only the expected value's low 32 bits count.
  t = now();
  answer = rattle_darwin_wait(address(&word), 0xffffffff00000007ull, 1, 20 * 1000 * 1000);
  CHECK(answer == -110 && now() - t >= 0.015, "upper bits of expected are ignored");

  CHECK(rattle_darwin_wake(address(&word), 1) == 0, "a wake with no waiter");
  CHECK(rattle_darwin_wake(address(&word), 0) == 0, "a wake of none");
  CHECK(rattle_darwin_wake(address(&word), 0xffffffff) == 0, "a wake of all, with none");
}

struct waiter {
  uint32_t *word;
  uint32_t expected;
  uint64_t has_timeout, nanoseconds;
  double waited;
  int64_t answer;
  uint32_t *started;
};

static void *waiting(void *argument) {
  struct waiter *w = argument;
  __atomic_add_fetch(w->started, 1, __ATOMIC_SEQ_CST);
  double t = now();
  do {
    w->answer = rattle_darwin_wait(address(w->word), w->expected, w->has_timeout, w->nanoseconds);
  } while (w->answer == 0 && load(w->word) == w->expected && now() - t < 10);
  w->waited = now() - t;
  return NULL;
}

static void test_wake_all_and_one(void) {
  enum { N = 8 };
  uint32_t word = 0, started = 0;
  pthread_t threads[N];
  struct waiter waiters[N];
  for (int i = 0; i < N; i++) {
    waiters[i] = (struct waiter){&word, 0, 1, 5ull * 1000 * 1000 * 1000, 0, 0, &started};
    pthread_create(&threads[i], NULL, waiting, &waiters[i]);
  }
  while (load(&started) < N) sched_yield();
  usleep(50 * 1000);
  double t = now();
  store(&word, 1);
  rattle_darwin_wake(address(&word), 0xffffffff);
  for (int i = 0; i < N; i++) pthread_join(threads[i], NULL);
  int all = 1;
  for (int i = 0; i < N; i++) all &= waiters[i].answer == 0 && waiters[i].waited < 4;
  CHECK(all, "wake(all) woke all 8 waiters before their 5 s timeout");
  CHECK(now() - t < 2, "and quickly (%.3f s)", now() - t);

  // has_timeout is a bool: 0x100 is false, so a 1 ns timeout doesn't apply.
  word = 0;
  started = 0;
  waiters[0] = (struct waiter){&word, 0, 0x100, 1, 0, 0, &started};
  pthread_create(&threads[0], NULL, waiting, &waiters[0]);
  while (load(&started) < 1) sched_yield();
  usleep(100 * 1000);
  store(&word, 2);
  rattle_darwin_wake(address(&word), 1);
  pthread_join(threads[0], NULL);
  CHECK(waiters[0].answer == 0 && waiters[0].waited >= 0.08,
        "has_timeout 0x100 waits for the wake (%.3f s, %lld)", waiters[0].waited,
        (long long)waiters[0].answer);

  // wake(1) wakes at least one of two.
  word = 0;
  started = 0;
  for (int i = 0; i < 2; i++) {
    waiters[i] = (struct waiter){&word, 0, 1, 3ull * 1000 * 1000 * 1000, 0, 0, &started};
    pthread_create(&threads[i], NULL, waiting, &waiters[i]);
  }
  while (load(&started) < 2) sched_yield();
  usleep(50 * 1000);
  store(&word, 1);
  rattle_darwin_wake(address(&word), 1);
  usleep(200 * 1000);
  rattle_darwin_wake(address(&word), 1);
  for (int i = 0; i < 2; i++) pthread_join(threads[i], NULL);
  CHECK(waiters[0].waited < 2.5 && waiters[1].waited < 2.5, "two wake(1) woke both");
}

// Ping-pong: two threads take turns through one word, 20000 times each.
struct pong {
  uint32_t *word;
  uint32_t parity;
  int rounds, timeouts;
};

static void *ponging(void *argument) {
  struct pong *p = argument;
  for (int i = 0; i < p->rounds; i++) {
    uint32_t mine = 2 * i + p->parity;
    double t = now();
    for (;;) {
      uint32_t seen = load(p->word);
      if (seen == mine) break;
      if (rattle_darwin_wait(address(p->word), seen, 1, 1000ull * 1000 * 1000) == -110)
        p->timeouts++;
      if (now() - t > 20) return NULL;
    }
    store(p->word, mine + 1);
    rattle_darwin_wake(address(p->word), 1);
  }
  return NULL;
}

// A futex mutex (0 free, 1 taken, 2 taken with waiters), as std's.
static void lock(uint32_t *m) {
  uint32_t c = 0;
  if (__atomic_compare_exchange_n(m, &c, 1, 0, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) return;
  if (c != 2) c = __atomic_exchange_n(m, 2, __ATOMIC_ACQUIRE);
  while (c != 0) {
    rattle_darwin_wait(address(m), 2, 1, 2000ull * 1000 * 1000);
    c = __atomic_exchange_n(m, 2, __ATOMIC_ACQUIRE);
  }
}

static void unlock(uint32_t *m) {
  if (__atomic_exchange_n(m, 0, __ATOMIC_RELEASE) == 2) rattle_darwin_wake(address(m), 1);
}

struct counting {
  uint32_t *mutex;
  uint64_t *count;
  int rounds;
};

static void *counting(void *argument) {
  struct counting *c = argument;
  for (int i = 0; i < c->rounds; i++) {
    lock(c->mutex);
    uint64_t v = *(volatile uint64_t *)c->count;
    *(volatile uint64_t *)c->count = v + 1;
    unlock(c->mutex);
  }
  return NULL;
}

static void test_races(void) {
  uint32_t word = 0;
  struct pong a = {&word, 0, 20000, 0}, b = {&word, 1, 20000, 0};
  pthread_t ta, tb;
  double t = now();
  pthread_create(&ta, NULL, ponging, &a);
  pthread_create(&tb, NULL, ponging, &b);
  pthread_join(ta, NULL);
  pthread_join(tb, NULL);
  CHECK(load(&word) == 40000, "ping-pong of 40000 turns ended at %u", load(&word));
  CHECK(a.timeouts + b.timeouts == 0, "with no lost wakeup (%d timeouts)", a.timeouts + b.timeouts);
  printf("# ping-pong: 40000 turns in %.2f s\n", now() - t);

  enum { N = 8, ROUNDS = 20000 };
  uint32_t mutex = 0;
  uint64_t count = 0;
  pthread_t threads[N];
  struct counting c = {&mutex, &count, ROUNDS};
  t = now();
  for (int i = 0; i < N; i++) pthread_create(&threads[i], NULL, counting, &c);
  for (int i = 0; i < N; i++) pthread_join(threads[i], NULL);
  CHECK(count == (uint64_t)N * ROUNDS, "futex mutex: %llu of %d increments",
        (unsigned long long)count, N * ROUNDS);
  CHECK(now() - t < 30, "in %.2f s", now() - t);
  printf("# mutex: %d threads x %d in %.2f s\n", N, ROUNDS, now() - t);
}

// ---- The routines' twins, called as Rattle code calls them

static uint64_t in[16], out[17];
static uint8_t q_in[128], q_out[128];

static void set_inputs(uint64_t x0, uint64_t x1, uint64_t x2, uint64_t x3, uint64_t x4,
                       uint64_t x5) {
  uint64_t first[6] = {x0, x1, x2, x3, x4, x5};
  for (int i = 0; i < 16; i++) in[i] = 0x1111111111111111ull * (uint64_t)(i + 1);
  memcpy(in, first, sizeof first);
  for (int i = 0; i < 128; i++) q_in[i] = (uint8_t)(i * 7 + 3);
}

// x0-x2, x4, x5, x22-x28, v0-v7 are kept; `kept0` is what x0 must be after (narrowed or not).
static int kept(uint64_t kept0) {
  int ok = out[0] == kept0 && out[1] == in[1] && out[2] == in[2] && out[4] == in[4] &&
           out[5] == in[5] && !memcmp(q_in, q_out, sizeof q_in);
  for (int i = 9; i < 16; i++) ok &= out[i] == in[i];
  return ok;
}

static void test_routines(void) {
  set_inputs(1, 2, 3, 4, 5, 6);
  test_call(twin_getpid, in, out, q_in, q_out);
  CHECK(out[6] == (uint64_t)getpid(), "getpid routine: x6 = %llu", (unsigned long long)out[6]);
  CHECK(kept(1), "getpid keeps x0-x2, x4, x5, x22-x28 and v0-v7");
  uint64_t frame = out[16];
  set_inputs(1, 2, 3, 4, 5, 6);
  test_call(twin_getpid, in, out, q_in, q_out);
  CHECK(out[16] == frame, "and x29");

  int fds[2];
  CHECK(pipe(fds) == 0, "pipe");
  set_inputs(0xdead000000000000ull | (uint64_t)fds[1], address("routine\n"), 8, 77, 0, 0);
  test_call(twin_write, in, out, q_in, q_out);
  CHECK(out[6] == 8, "write through a dirty upper half: x6 = %lld", (long long)out[6]);
  CHECK(kept((uint64_t)fds[1]), "write keeps its registers; x0 is narrowed, as on x86");
  char buffer[16] = {0};
  CHECK(read(fds[0], buffer, sizeof buffer) == 8 && !memcmp(buffer, "routine\n", 8), "read back");

  set_inputs(0xffffffff00000000ull | (uint64_t)fds[1], 0, 0, 0, 0, 0);
  test_call(twin_close, in, out, q_in, q_out);
  CHECK(out[6] == 0, "close of a narrowed fd answers 0, not %lld", (long long)out[6]);
  CHECK(fcntl(fds[1], F_GETFD) == -1 && errno == EBADF, "and the fd is closed");
  set_inputs((uint64_t)fds[1], 0, 0, 0, 0, 0);
  test_call(twin_close, in, out, q_in, q_out);
  CHECK((int64_t)out[6] == -9, "a second close answers -EBADF (-9)");
  close(fds[0]);

  set_inputs(100000, 9, 9, 9, 9, 9);
  test_call(twin_map_pages, in, out, q_in, q_out);
  uint64_t pages = out[6];
  CHECK(pages && pages % RATTLE_DARWIN_PAGE == 0, "MapPages routine");
  CHECK(kept(100000), "MapPages keeps its registers");
  memset((void *)pages, 1, 100000);
  set_inputs(pages, 100000, 0, 0, 0, 0);
  test_call(twin_unmap_pages, in, out, q_in, q_out);
  CHECK(out[6] == 0 && !is_mapped((void *)pages), "UnmapPages routine");
  set_inputs(pages, 1, 2, 0, 0, 0);
  test_call(twin_remap_pages, in, out, q_in, q_out);
  CHECK(out[6] == 0 && kept(pages), "RemapPages gives null");

  uint32_t word = 5;
  set_inputs(address(&word), 5, 1, 20 * 1000 * 1000, 0, 0);
  double t = now();
  test_call(twin_wait, in, out, q_in, q_out);
  CHECK((int64_t)out[6] == -110 && now() - t >= 0.015, "Wait routine times out");
  CHECK(kept(address(&word)), "Wait keeps its registers");
  set_inputs(address(&word), 1, 0, 0, 0, 0);
  test_call(twin_wake, in, out, q_in, q_out);
  CHECK(out[6] == 0 && kept(address(&word)), "Wake routine");

  // report goes to standard error: catch it in a pipe.
  CHECK(pipe(fds) == 0, "pipe");
  int saved = dup(2);
  dup2(fds[1], 2);
  set_inputs(address("panic text\n"), 11, 0, 0, 0, 0);
  test_call(twin_report, in, out, q_in, q_out);
  dup2(saved, 2);
  close(saved);
  close(fds[1]);
  memset(buffer, 0, sizeof buffer);
  CHECK(read(fds[0], buffer, sizeof buffer) == 11 && !memcmp(buffer, "panic text\n", 11),
        "report writes to standard error");
  CHECK(out[6] == 11 && kept(address("panic text\n")), "report answers 11");
  close(fds[0]);
}

// ---- Spawn, through the twin

// What a spawned thread saw; test_entry_code fills the first five words.
struct test_thread {
  uint64_t sp, x27, x28, x29, x7;
  uint32_t done;
  int touch_guard;
  uint64_t local_address;
};

// The descriptor of the entry: the code's address, and the pointer that Rattle passes points just
// after it.
static const void *entry_descriptor[2] = {test_entry_code, 0};

static uint64_t entry_pointer(void) { return address(&entry_descriptor[1]); }

void test_entry_c(struct test_thread *t) {
  volatile char here = 0;
  t->local_address = address((const void *)&here);
  char *low = (char *)(uintptr_t)(t->x27 - RESERVE);
  if (t->touch_guard) {
    low[-1] = 1;  // the guard: this must end the process
    return;
  }
  low[0] = 1;  // the region's first byte is the reserve's
  store(&t->done, 1);
  rattle_darwin_wake(address(&t->done), 1);
}

static int join(struct test_thread *t, double seconds) {
  double start = now();
  while (!load(&t->done)) {
    if (now() - start > seconds) return 0;
    rattle_darwin_wait(address(&t->done), 0, 1, 100 * 1000 * 1000);
  }
  return 1;
}

static uint64_t spawn_twin(struct test_thread *t, uint64_t size) {
  set_inputs(entry_pointer(), address(t), size, 0, 0, 0);
  test_call(twin_spawn, in, out, q_in, q_out);
  return out[6];
}

static void test_spawn(void) {
  test_settings[RATTLE_DARWIN_SETTINGS_STACK_SIZE / 8] = 1 << 20;
  uint64_t locals = address(test_locals_end) - address(test_locals_start);

  struct test_thread t = {0};
  CHECK(spawn_twin(&t, 0) == 1, "Spawn routine answers true");
  CHECK(kept(entry_pointer()), "Spawn keeps its registers");
  CHECK(join(&t, 5), "the thread ran and signalled");
  if (load(&t.done)) {
    uint64_t region = rattle_darwin_region_bytes(0, RESERVE, locals, 1 << 20);
    uint64_t low = t.x27 - RESERVE, top = low + region - locals;
    CHECK(t.sp == top && t.sp % 16 == 0, "sp starts at the stack's end (%#llx, %#llx)",
          (unsigned long long)t.sp, (unsigned long long)top);
    CHECK(top - t.x27 >= (1 << 20), "a default stack of at least 1 MiB above the limit");
    CHECK(t.x28 == top - address(test_first_local), "x28 is the thread pointer");
    CHECK(t.x29 == 0, "x29 = 0 ends a backtrace");
    CHECK(t.x7 == entry_pointer(), "x7 is the descriptor");
    CHECK(t.local_address < t.sp && t.local_address > t.x27, "C runs on the region's stack");
    double start = now();
    while (is_mapped((void *)low) && now() - start < 3) usleep(1000);
    CHECK(!is_mapped((void *)low), "the region is unmapped when the thread ends");
  }

  enum { N = 64 };
  static struct test_thread many[N];
  int spawned = 0;
  for (int i = 0; i < N; i++) {
    memset(&many[i], 0, sizeof many[i]);
    spawned += spawn_twin(&many[i], (uint64_t)(i % 4) * 300000) == 1;
  }
  int joined = 0;
  for (int i = 0; i < N; i++) joined += join(&many[i], 10);
  CHECK(spawned == N && joined == N, "64 threads: %d spawned, %d joined", spawned, joined);

  CHECK(spawn_twin(&t, 1ull << 60) == 0, "a stack beyond the address space is refused");
  CHECK(rattle_darwin_region_bytes(1ull << 60, RESERVE, locals, 0) ==
            ((1ull << 47) + locals + RESERVE + 16 + RATTLE_DARWIN_PAGE - 1) /
                RATTLE_DARWIN_PAGE * RATTLE_DARWIN_PAGE,
        "region size caps the stack at 2^47");
  CHECK(rattle_darwin_region_bytes(1, 1, 1, 0) == RATTLE_DARWIN_PAGE, "one page at least");
}

// ---- Children

// What test_main_c does on the twin start's stack, by RATTLE_TEST_MODE.
static int recurse(int depth) {
  volatile char buffer[1024];
  buffer[0] = (char)depth;
  return depth > 100000000 ? buffer[0] : recurse(depth + 1) + buffer[0];
}

int test_main_c(void) {
  const char *mode = getenv("RATTLE_TEST_MODE");
  if (mode && !strcmp(mode, "overflow")) return recurse(0) & 1;

  uint64_t sp = test_seen[0], limit = test_seen[1];
  int ok = 1;
#define EXPECT(c)                                                \
  do {                                                           \
    if (!(c)) {                                                  \
      ok = 0;                                                    \
      fprintf(stderr, "child start: failed %s:%d %s\n", __FILE__, __LINE__, #c); \
    }                                                            \
  } while (0)
  EXPECT(sp % RATTLE_DARWIN_PAGE == 0);
  EXPECT(sp - limit >= (1 << 20));  // RATTLE_STACK_BYTES=1048576
  EXPECT(sp - limit < (1 << 20) + 2 * RATTLE_DARWIN_PAGE);
  EXPECT(test_seen[2] == 0 && test_seen[3] == 0);  // x28, x29
  volatile char here = 0;
  EXPECT(address((const void *)&here) < sp && address((const void *)&here) > limit);
  char *low = (char *)(uintptr_t)(limit - RESERVE);
  low[0] = 1;
  EXPECT(test_settings[0] == address(test_settings) + 128);
  EXPECT(test_settings[1] == TABLES);
  EXPECT(test_settings[2] >= RATTLE_DARWIN_PAGE);
  EXPECT(test_pointer == address(&test_pointee));

  char **list = (char **)(uintptr_t)test_bounds[3];
  EXPECT(list[0] == (char *)(uintptr_t)test_bounds[0]);
  EXPECT(!strcmp(list[1], "--child") && !strcmp(list[2], "start") && !list[3]);
  EXPECT(test_bounds[4] == test_bounds[3] + 8 * 4);
  char **variables = (char **)(uintptr_t)test_bounds[4];
  int marks = 0, count = 0;
  for (; variables[count]; count++) marks += !strcmp(variables[count], "RATTLE_TEST_MARK=1");
  EXPECT(marks == 1);
  EXPECT(test_bounds[5] == test_bounds[4] + 8 * ((uint64_t)count + 1));
  EXPECT(variables[0] == (char *)(uintptr_t)test_bounds[1]);
  EXPECT(test_bounds[0] < test_bounds[1] && test_bounds[1] < test_bounds[2]);

  struct sigaction action;
  EXPECT(sigaction(SIGPIPE, NULL, &action) == 0 && action.sa_handler == SIG_IGN);
  int fds[2];
  EXPECT(pipe(fds) == 0);
  close(fds[0]);
  EXPECT(write(fds[1], "x", 1) == -1 && errno == EPIPE);
  return ok ? 42 : 1;
}

typedef int start_function(int, char **, char **);

static int child(const char *name, int argc, char **argv) {
  alarm(60);
  if (!strcmp(name, "start") || !strcmp(name, "overflow")) {
    if (!strcmp(name, "overflow")) setenv("RATTLE_TEST_MODE", "overflow", 1);
    return ((start_function *)(void *)twin_start)(argc, argv, environ);
  }
  uint64_t bounds[6], settings[3] = {0};
  struct rattle_darwin_stack stack =
      rattle_darwin_start(argc, argv, environ, bounds, settings, 8 << 20, RESERVE);
  if (!stack.top) return 3;
  char *low = (char *)(uintptr_t)(stack.limit - RESERVE);
  if (!strcmp(name, "main-floor")) {
    low[0] = 1;
    ((volatile char *)(uintptr_t)stack.top)[-1] = 1;
    return 0;
  }
  if (!strcmp(name, "main-guard")) {
    ((volatile char *)low)[-1] = 1;
    return 0;
  }
  if (!strcmp(name, "main-guard-bottom")) {
    ((volatile char *)low)[-RATTLE_DARWIN_GUARD] = 1;
    return 0;
  }
  if (!strcmp(name, "thread-guard")) {
    test_settings[RATTLE_DARWIN_SETTINGS_STACK_SIZE / 8] = 1 << 20;
    static struct test_thread t;
    t.touch_guard = 1;
    if (spawn_twin(&t, 0) != 1) return 4;
    sleep(10);
    return 0;
  }
  return 2;
}

// Runs `self --child name` with `extra` added to the environment. It gives the exit status, or 1000
// plus the signal, or -1 if it ran past `seconds`.
static int run_child(const char *name, const char *extra, double seconds) {
  char *argv[] = {(char *)self, "--child", (char *)name, NULL};
  int count = 0;
  while (environ[count]) count++;
  char **env = calloc((size_t)count + 3, sizeof *env);
  int n = 0;
  for (int i = 0; i < count; i++)
    if (strncmp(environ[i], "RATTLE_", 7)) env[n++] = environ[i];
  env[n++] = "RATTLE_TEST_MARK=1";
  if (extra) env[n++] = (char *)extra;
  pid_t pid;
  if (posix_spawn(&pid, self, NULL, NULL, argv, env)) return -2;
  free(env);
  double start = now();
  int status;
  for (;;) {
    pid_t done = waitpid(pid, &status, WNOHANG);
    if (done == pid) break;
    if (now() - start > seconds) {
      kill(pid, SIGKILL);
      waitpid(pid, &status, 0);
      return -1;
    }
    usleep(5000);
  }
  if (WIFSIGNALED(status)) return 1000 + WTERMSIG(status);
  return WEXITSTATUS(status);
}

// Under AddressSanitizer, its own handler reports the fault and aborts.
static int is_fault(int result) {
#ifdef RATTLE_TEST_SANITIZED
  if (result == 1000 + SIGABRT) return 1;
#endif
  return result == 1000 + SIGBUS || result == 1000 + SIGSEGV;
}

static void test_children(void) {
  int r = run_child("start", "RATTLE_STACK_BYTES=1048576", 30);
  CHECK(r == 42, "the twin start ran main on its stack and returned its 42: %d", r);
  r = run_child("main-floor", NULL, 30);
  CHECK(r == 0, "the main stack's lowest and highest bytes are writable: %d", r);
  r = run_child("main-guard", NULL, 30);
  CHECK(is_fault(r), "the byte below the main stack faults: %d", r);
  r = run_child("main-guard-bottom", NULL, 30);
  CHECK(is_fault(r), "the guard's lowest byte faults: %d", r);
  r = run_child("thread-guard", NULL, 30);
  CHECK(is_fault(r), "the byte below a thread's region faults: %d", r);
  r = run_child("overflow", "RATTLE_STACK_BYTES=262144", 30);
  CHECK(is_fault(r), "runaway recursion on the main stack ends in the guard: %d", r);
  r = run_child("start", "RATTLE_STACK_BYTES=lots", 30);
  CHECK(r == 1000 + SIGTRAP, "a bad RATTLE_STACK_BYTES ends at Overflow (SIGTRAP): %d", r);
}

// ---- --dump

struct twin {
  const char *name;
  const char *start, *end;
};

static void dump(void) {
  const struct twin twins[] = {
      {"start_head", twin_start, twin_start_head_end},
      {"start_tail", twin_start_head_end, twin_start_end},
      {"spawn", twin_spawn, twin_spawn_end},
      {"getpid", twin_getpid, twin_getpid_end},
      {"close", twin_close, twin_close_end},
      {"write", twin_write, twin_write_end},
      {"copy_file_range", twin_copy_file_range, twin_copy_file_range_end},
      {"map_pages", twin_map_pages, twin_map_pages_end},
      {"unmap_pages", twin_unmap_pages, twin_unmap_pages_end},
      {"wait", twin_wait, twin_wait_end},
      {"wake", twin_wake, twin_wake_end},
      {"report", twin_report, twin_report_end},
      {"remap_pages", twin_remap_pages, twin_remap_pages_end},
      {"panic", twin_panic, twin_panic_end},
      {"overflow", twin_overflow, twin_overflow_end},
  };
  for (size_t i = 0; i < sizeof twins / sizeof twins[0]; i++) {
    const uint32_t *word = (const uint32_t *)(const void *)twins[i].start;
    size_t count = (size_t)(twins[i].end - twins[i].start) / 4;
    printf("twin %s %#llx %zu", twins[i].name, (unsigned long long)address(twins[i].start), count);
    for (size_t j = 0; j < count; j++) printf(" %08x", word[j]);
    printf("\n");
  }
  // Where each of the runtime's targets is in this program, by the names that the Rattle dump uses.
  const struct {
    const char *name;
    const void *at;
  } symbols[] = {
      {"rattle_linux_call", (const void *)rattle_linux_call},
      {"rattle_darwin_map_pages", (const void *)rattle_darwin_map_pages},
      {"rattle_darwin_unmap_pages", (const void *)rattle_darwin_unmap_pages},
      {"rattle_darwin_wait", (const void *)rattle_darwin_wait},
      {"rattle_darwin_wake", (const void *)rattle_darwin_wake},
      {"rattle_darwin_report", (const void *)rattle_darwin_report},
      {"rattle_darwin_start", (const void *)rattle_darwin_start},
      {"rattle_darwin_spawn", (const void *)rattle_darwin_spawn},
      {"main", test_main_code},
      {"settings", test_settings},
      {"input_bounds", test_bounds},
      {"overflow", test_overflow_code},
      {"load_address", test_load_address},
      {"pointers_start", test_pointers_start},
      {"pointers_end", test_pointers_end},
      {"locals_start", test_locals_start},
      {"locals_end", test_locals_end},
      {"first_local", test_first_local},
      {"locals_align", test_locals_align},
  };
  for (size_t i = 0; i < sizeof symbols / sizeof symbols[0]; i++)
    printf("symbol %s %#llx\n", symbols[i].name, (unsigned long long)address(symbols[i].at));
}

int main(int argc, char **argv) {
  self = argv[0];
  if (argc >= 3 && !strcmp(argv[1], "--child")) return child(argv[2], argc, argv);
  if (argc >= 2 && !strcmp(argv[1], "--dump")) {
    dump();
    return 0;
  }
  setvbuf(stdout, NULL, _IONBF, 0);
  // --only NAME runs one group, as a negative control does.
  const char *only = argc >= 3 && !strcmp(argv[1], "--only") ? argv[2] : NULL;
#define GROUP(name) if (!only || !strcmp(only, #name)) test_##name()
  GROUP(pages);
  GROUP(wait_alone);
  GROUP(wake_all_and_one);
  GROUP(races);
  GROUP(routines);
  GROUP(spawn);
  GROUP(children);
  printf("%d checks, %d failed\n", checks, failures);
  return failures != 0;
}
