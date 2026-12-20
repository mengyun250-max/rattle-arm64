// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

// Tests of the Linux personality, in C, before any Rattle code uses it. Each call goes through
// rattle_linux_call with Linux's numbers, flags and layouts, as a Rattle stub would make it.
// Run with a scratch directory: `./test_shim DIR`. It exits 0 if every check passed.

#define _DARWIN_C_SOURCE 1

#include "../shim.h"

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
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

static int checks, failures;

#define CHECK(condition, ...)                                         \
    do {                                                              \
        checks++;                                                     \
        if (!(condition)) {                                           \
            failures++;                                               \
            printf("FAIL %s:%d: %s: ", __FILE__, __LINE__, #condition); \
            printf(__VA_ARGS__);                                      \
            printf("\n");                                             \
        }                                                             \
    } while (0)

#define EQ(actual, expected)                                                       \
    do {                                                                           \
        long actual_ = (long)(actual), expected_ = (long)(expected);               \
        CHECK(actual_ == expected_, "got %ld, wanted %ld", actual_, expected_);    \
    } while (0)

// A Linux call by name, with up to six arguments; the rest are 0.
#define L(name, ...) call(RATTLE_LINUX_SYS_##name, (long[6]){__VA_ARGS__})
#define A(x) ((long)(uintptr_t)(x))

static long call(long number, const long *a) {
    return rattle_linux_call(a[0], a[1], a[2], a[3], a[4], a[5], number);
}

static uint64_t u64_at(const unsigned char *b, int offset) {
    uint64_t v;
    memcpy(&v, b + offset, 8);
    return v;
}

static uint32_t u32_at(const unsigned char *b, int offset) {
    uint32_t v;
    memcpy(&v, b + offset, 4);
    return v;
}

static uint16_t u16_at(const unsigned char *b, int offset) {
    uint16_t v;
    memcpy(&v, b + offset, 2);
    return v;
}

static char scratch[1024];

static const char *path_of(const char *name) {
    static char paths[8][1200];
    static int next;
    char *path = paths[next++ % 8];
    snprintf(path, 1200, "%s/%s", scratch, name);
    return path;
}

// Linux's numbers, written out here so that the shim's own can't hide a mistake.
enum { O_WRONLY_ = 01, O_RDWR_ = 02, O_CREAT_ = 0100, O_EXCL_ = 0200, O_TRUNC_ = 01000,
       O_APPEND_ = 02000, O_NONBLOCK_ = 04000, O_DIRECTORY_ = 0200000, O_CLOEXEC_ = 02000000,
       AT_FDCWD_ = -100, AT_SYMLINK_NOFOLLOW_ = 0x100, AT_REMOVEDIR_ = 0x200,
       AT_EMPTY_PATH_ = 0x1000 };

static void test_errno_map(void) {
    EQ(rattle_linux_errno(EPERM), 1);
    EQ(rattle_linux_errno(ENOENT), 2);
    EQ(rattle_linux_errno(EBADF), 9);
    EQ(rattle_linux_errno(EAGAIN), 11);
    EQ(rattle_linux_errno(EWOULDBLOCK), 11);
    EQ(rattle_linux_errno(EDEADLK), 35);
    EQ(rattle_linux_errno(ENAMETOOLONG), 36);
    EQ(rattle_linux_errno(ENOLCK), 37);
    EQ(rattle_linux_errno(ENOSYS), 38);
    EQ(rattle_linux_errno(ENOTEMPTY), 39);
    EQ(rattle_linux_errno(ELOOP), 40);
    EQ(rattle_linux_errno(ENOATTR), 61);
    EQ(rattle_linux_errno(EOVERFLOW), 75);
    EQ(rattle_linux_errno(ENOTSOCK), 88);
    EQ(rattle_linux_errno(ENOPROTOOPT), 92);
    EQ(rattle_linux_errno(ENOTSUP), 95);
    EQ(rattle_linux_errno(EOPNOTSUPP), 95);
    EQ(rattle_linux_errno(EAFNOSUPPORT), 97);
    EQ(rattle_linux_errno(EADDRINUSE), 98);
    EQ(rattle_linux_errno(ECONNRESET), 104);
    EQ(rattle_linux_errno(ENOTCONN), 107);
    EQ(rattle_linux_errno(ETIMEDOUT), 110);
    EQ(rattle_linux_errno(ECONNREFUSED), 111);
    EQ(rattle_linux_errno(EINPROGRESS), 115);
    EQ(rattle_linux_errno(ECANCELED), 125);
    // Every Darwin errno maps to a Linux one.
    for (int e = 1; e <= ELAST; e++) {
        int l = rattle_linux_errno(e);
        CHECK(l >= 1 && l <= 133, "darwin errno %d -> %d", e, l);
    }
    // And through real calls.
    EQ(L(write, 99, A("x"), 1), -9);
    EQ(L(openat, AT_FDCWD_, A(path_of("no-such-file")), 0), -2);
    EQ(L(close, 12345), -9);
}

static void test_files(void) {
    const char *file = path_of("file.txt");
    long fd = L(openat, AT_FDCWD_, A(file), O_WRONLY_ | O_CREAT_ | O_TRUNC_ | O_CLOEXEC_, 0644);
    CHECK(fd >= 3, "openat gave %ld", fd);
    EQ(L(fcntl, fd, 1 /* F_GETFD */), 1);
    EQ(L(write, fd, A("hello world\n"), 12), 12);
    EQ(L(close, fd), 0);
    EQ(L(close, fd), -9);

    EQ(L(openat, AT_FDCWD_, A(file), O_WRONLY_ | O_CREAT_ | O_EXCL_, 0644), -17);
    EQ(L(openat, AT_FDCWD_, A(file), O_DIRECTORY_), -20);
    EQ(L(open, A(path_of("missing/dir/file")), 0), -2);

    fd = L(open, A(file), 0);
    CHECK(fd >= 3, "open gave %ld", fd);
    EQ(L(fcntl, fd, 1), 0);
    char buffer[64] = {0};
    EQ(L(read, fd, A(buffer), sizeof buffer), 12);
    CHECK(!memcmp(buffer, "hello world\n", 12), "read %s", buffer);
    EQ(L(read, fd, A(buffer), sizeof buffer), 0);
    EQ(L(lseek, fd, 0, 2 /* SEEK_END */), 12);
    EQ(L(lseek, fd, 6, 0 /* SEEK_SET */), 6);
    EQ(L(lseek, fd, 0, 1 /* SEEK_CUR */), 6);
    EQ(L(lseek, fd, 0, 9), -22);
    memset(buffer, 0, sizeof buffer);
    EQ(L(pread64, fd, A(buffer), 5, 6), 5);
    CHECK(!strcmp(buffer, "world"), "pread64 read %s", buffer);
    EQ(L(write, fd, A("x"), 1), -9);  // Opened for reading only.
    EQ(L(close, fd), 0);

    // Flags read back as Linux's.
    fd = L(openat, AT_FDCWD_, A(file), O_RDWR_ | O_APPEND_ | O_NONBLOCK_);
    long flags = L(fcntl, fd, 3 /* F_GETFL */);
    CHECK((flags & 3) == 2 && flags & O_APPEND_ && flags & O_NONBLOCK_, "F_GETFL %#lx", flags);
    EQ(L(fcntl, fd, 4 /* F_SETFL */, 0), 0);
    flags = L(fcntl, fd, 3);
    CHECK(!(flags & O_APPEND_) && !(flags & O_NONBLOCK_), "F_SETFL then F_GETFL %#lx", flags);
    long copy = L(fcntl, fd, 1030 /* F_DUPFD_CLOEXEC */, 10);
    CHECK(copy >= 10, "F_DUPFD_CLOEXEC gave %ld", copy);
    EQ(L(fcntl, copy, 1), 1);
    EQ(L(dup3, copy, copy, 0), -22);
    long third = L(dup3, fd, 40, O_CLOEXEC_);
    EQ(third, 40);
    EQ(L(fcntl, 40, 1), 1);
    EQ(L(close, 40), 0);
    EQ(L(close, copy), 0);

    // A write lock, in Linux's `struct flock`, then F_GETLK sees none from this process.
    struct { int16_t type, whence; int32_t pad; int64_t start, length; int32_t pid, pad2; } lk;
    memset(&lk, 0, sizeof lk);
    lk.type = 1;  // F_WRLCK
    lk.length = 0;
    EQ(L(fcntl, fd, 6 /* F_SETLK */, A(&lk)), 0);
    lk.type = 1;
    EQ(L(fcntl, fd, 5 /* F_GETLK */, A(&lk)), 0);
    EQ(lk.type, 2);  // F_UNLCK
    lk.type = 7;
    EQ(L(fcntl, fd, 6, A(&lk)), -22);
    // On Darwin an fcntl lock and a flock lock on one file conflict (on Linux they don't), so
    // let go of the first before taking the second.
    EQ(L(flock, fd, 2 | 4 /* LOCK_EX | LOCK_NB */), -11);
    lk.type = 2;
    EQ(L(fcntl, fd, 6, A(&lk)), 0);
    EQ(L(flock, fd, 2 | 4), 0);
    EQ(L(flock, fd, 8 /* LOCK_UN */), 0);
    L(close, fd);

    fd = L(openat, AT_FDCWD_, A(path_of("vector.txt")), O_RDWR_ | O_CREAT_, 0644);

    // Vectored and pwritev2 at the file's own offset (-1), as the runtime's report writes.
    struct iovec parts[2] = {{"ab", 2}, {"cd", 2}};
    EQ(L(pwritev2, fd, A(parts), 2, -1, 0, 0), 4);
    EQ(L(pwritev2, fd, A(parts), 2, -1, 0, 8 /* RWF_NOWAIT */), -95);
    EQ(L(writev, fd, A(parts), 1), 2);
    char vector[8] = {0};
    EQ(L(pread64, fd, A(vector), sizeof vector, 0), 6);
    CHECK(!memcmp(vector, "abcdab", 6), "pwritev2 and writev wrote %s", vector);
    EQ(L(ftruncate, fd, 3), 0);
    EQ(L(ftruncate, fd, -1), -22);
    EQ(L(fsync, fd), 0);
    EQ(L(fdatasync, fd), 0);
    EQ(L(close, fd), 0);

    // A pipe: a write, then pread64 on it is ESPIPE.
    int fds[2];
    EQ(L(pipe2, A(fds), 0), 0);
    EQ(L(write, fds[1], A("kernel"), 6), 6);
    EQ(L(pread64, fds[0], A(buffer), 6, 0), -29);
    EQ(L(read, fds[0], A(buffer), 6), 6);
    CHECK(!memcmp(buffer, "kernel", 6), "read %.6s", buffer);
    L(close, fds[0]);
    L(close, fds[1]);
}

static void test_status(void) {
    const char *file = path_of("status.txt");
    long fd = L(openat, AT_FDCWD_, A(file), O_WRONLY_ | O_CREAT_ | O_TRUNC_, 0640);
    EQ(L(write, fd, A("0123456789abcdef"), 16), 16);

    unsigned char b[144];
    memset(b, 0xee, sizeof b);
    EQ(L(newfstatat, AT_FDCWD_, A(file), A(b), 0), 0);
    struct stat s;
    stat(file, &s);
    // The offsets that library/std/src/fs/status.rt reads.
    EQ(u64_at(b, 8), s.st_ino);
    EQ(u64_at(b, 16), s.st_nlink);
    EQ(u32_at(b, 24), s.st_mode);
    EQ(u32_at(b, 24) / 0x1000 % 16, 8);  // REGULAR
    EQ(u32_at(b, 24) & 0777, 0640 & ~0022 & 0777);
    EQ(u32_at(b, 28), s.st_uid);
    EQ(u32_at(b, 32), s.st_gid);
    EQ(u64_at(b, 48), 16);
    EQ(u64_at(b, 56), s.st_blksize);
    EQ(u64_at(b, 64), s.st_blocks);
    EQ(u64_at(b, 72), s.st_atimespec.tv_sec);
    EQ(u64_at(b, 80), s.st_atimespec.tv_nsec);
    EQ(u64_at(b, 88), s.st_mtimespec.tv_sec);
    EQ(u64_at(b, 96), s.st_mtimespec.tv_nsec);
    EQ(u64_at(b, 104), s.st_ctimespec.tv_sec);
    EQ(u64_at(b, 112), s.st_ctimespec.tv_nsec);
    EQ(u64_at(b, 120) | u64_at(b, 128) | u64_at(b, 136), 0);
    // The device, in Linux's encoding, decodes to Darwin's major and minor.
    uint64_t device = u64_at(b, 0);
    uint32_t major_ = (uint32_t)(((device >> 8) & 0xfff) | ((device >> 32) & ~0xfffull));
    uint32_t minor_ = (uint32_t)((device & 0xff) | ((device >> 12) & ~0xffull));
    EQ(major_, major(s.st_dev));
    EQ(minor_, minor(s.st_dev));

    unsigned char f[144];
    EQ(L(fstat, fd, A(f)), 0);
    CHECK(!memcmp(b, f, 48) && u64_at(f, 48) == 16, "fstat differs from newfstatat");
    unsigned char e[144];
    EQ(L(newfstatat, fd, A(""), A(e), AT_EMPTY_PATH_), 0);
    EQ(u64_at(e, 8), s.st_ino);
    EQ(L(newfstatat, AT_FDCWD_, A(file), A(e), 0x4000000), -22);

    // Links, directories and lstat.
    const char *link_ = path_of("status.link");
    EQ(L(symlink, A("status.txt"), A(link_)), 0);
    EQ(L(newfstatat, AT_FDCWD_, A(link_), A(e), AT_SYMLINK_NOFOLLOW_), 0);
    EQ(u32_at(e, 24) / 0x1000 % 16, 10);
    EQ(L(lstat, A(link_), A(e)), 0);
    EQ(u32_at(e, 24) / 0x1000 % 16, 10);
    EQ(L(stat, A(link_), A(e)), 0);
    EQ(u64_at(e, 8), s.st_ino);
    char target[64] = {0};
    EQ(L(readlink, A(link_), A(target), sizeof target), 10);
    CHECK(!strcmp(target, "status.txt"), "readlink gave %s", target);
    EQ(L(stat, A(scratch), A(e)), 0);
    EQ(u32_at(e, 24) / 0x1000 % 16, 4);  // DIRECTORY
    EQ(L(stat, A(path_of("nothing")), A(e)), -2);

    // statx isn't there, so std falls back on newfstatat.
    unsigned char x[256];
    EQ(L(statx, AT_FDCWD_, A(file), 0, 0xfff, A(x)), -38);

    // Times: UTIME_OMIT keeps the access time, and the change shows in the status.
    int64_t times[4] = {0, 0x3ffffffe /* UTIME_OMIT */, 1000000000, 123456789};
    EQ(L(utimensat, AT_FDCWD_, A(file), A(times), 0), 0);
    EQ(L(newfstatat, AT_FDCWD_, A(file), A(e), 0), 0);
    EQ(u64_at(e, 88), 1000000000);
    EQ(u64_at(e, 96), 123456789);
    EQ(u64_at(e, 72), u64_at(b, 72));

    // Access, permissions and ownership.
    EQ(L(access, A(file), 4 /* R_OK */), 0);
    EQ(L(faccessat2, AT_FDCWD_, A(file), 1 /* X_OK */, 0), -13);
    EQ(L(fchmodat, AT_FDCWD_, A(file), 0700), 0);
    EQ(L(faccessat2, AT_FDCWD_, A(file), 1, 0x200 /* AT_EACCESS */), 0);
    EQ(L(fchown, fd, 0xffffffffL, 0xffffffffL), 0);

    // Extended attributes: Linux's ENODATA for a missing one.
    EQ(L(fsetxattr, fd, A("user.rattle"), A("v1"), 2, 1 /* XATTR_CREATE */), 0);
    EQ(L(fsetxattr, fd, A("user.rattle"), A("v2"), 2, 1), -17);
    char value[8] = {0};
    EQ(L(getxattr, A(file), A("user.rattle"), A(value), sizeof value), 2);
    CHECK(!strcmp(value, "v1"), "getxattr gave %s", value);
    EQ(L(getxattr, A(file), A("user.missing"), A(value), sizeof value), -61);
    EQ(L(fremovexattr, fd, A("user.rattle")), 0);

    // The file system.
    unsigned char fs[120];
    EQ(L(fstatfs, fd, A(fs)), 0);
    CHECK(u64_at(fs, 8) > 0 && u64_at(fs, 16) > 0, "statfs block size %llu blocks %llu",
          (unsigned long long)u64_at(fs, 8), (unsigned long long)u64_at(fs, 16));
    L(close, fd);
}

struct entry { char name[300]; int type; uint64_t inode; int seen; };

static void test_directories(void) {
    const char *directory = path_of("tree");
    EQ(L(mkdirat, AT_FDCWD_, A(directory), 0755), 0);
    EQ(L(mkdirat, AT_FDCWD_, A(directory), 0755), -17);
    char long_name[201];
    memset(long_name, 'n', 200);
    long_name[200] = 0;
    enum { FILES = 300 };
    static struct entry wanted[FILES + 6];
    int count = 0;
    char path[1600];
    for (int i = 0; i < FILES; i++) {
        snprintf(wanted[count].name, 300, "file-%03d", i);
        wanted[count++].type = 8;
    }
    snprintf(wanted[count].name, 300, "%s", long_name);
    wanted[count++].type = 8;
    snprintf(wanted[count].name, 300, "sub");
    wanted[count++].type = 4;
    snprintf(wanted[count].name, 300, "link");
    wanted[count++].type = 10;
    snprintf(wanted[count].name, 300, "fifo");
    wanted[count++].type = 1;
    snprintf(wanted[count].name, 300, ".");
    wanted[count++].type = 4;
    snprintf(wanted[count].name, 300, "..");
    wanted[count++].type = 4;
    for (int i = 0; i < count - 2; i++) {
        snprintf(path, sizeof path, "%s/%s", directory, wanted[i].name);
        if (wanted[i].type == 8) {
            long fd = L(openat, AT_FDCWD_, A(path), O_WRONLY_ | O_CREAT_, 0644);
            CHECK(fd >= 0, "create %s", path);
            L(close, fd);
        } else if (wanted[i].type == 4) {
            EQ(L(mkdir, A(path), 0755), 0);
        } else if (wanted[i].type == 10) {
            EQ(L(symlinkat, A("sub"), AT_FDCWD_, A(path)), 0);
        } else {
            EQ(L(mknodat, AT_FDCWD_, A(path), 0010644 /* S_IFIFO */, 0), 0);
        }
        struct stat s;
        lstat(path, &s);
        wanted[i].inode = s.st_ino;
    }
    struct stat s;
    lstat(directory, &s);
    wanted[count - 2].inode = s.st_ino;

    long fd = L(openat, AT_FDCWD_, A(directory), O_DIRECTORY_ | O_CLOEXEC_);
    CHECK(fd >= 0, "open directory gave %ld", fd);
    static unsigned char buffer[4096];
    int calls = 0, entries = 0, bad = 0;
    for (;;) {
        long got = L(getdents64, fd, A(buffer), sizeof buffer);
        CHECK(got >= 0, "getdents64 gave %ld", got);
        if (got <= 0) break;
        calls++;
        for (long at = 0; at < got;) {
            uint16_t record = u16_at(buffer, (int)at + 16);
            const char *name = (const char *)buffer + at + 19;
            size_t length = strlen(name);
            if (record % 8 || record < 19 + length + 1 || at + record > got) {
                bad++;
                break;
            }
            entries++;
            int found = 0;
            for (int i = 0; i < count; i++) {
                if (!strcmp(wanted[i].name, name)) {
                    found = 1;
                    wanted[i].seen++;
                    EQ(buffer[at + 18], wanted[i].type);
                    if (strcmp(name, "..")) EQ(u64_at(buffer, (int)at), wanted[i].inode);
                }
            }
            CHECK(found, "unexpected entry %s", name);
            at += record;
        }
    }
    EQ(bad, 0);
    EQ(entries, count);
    CHECK(calls > 1, "only %d getdents64 calls for %d entries", calls, entries);
    for (int i = 0; i < count; i++) CHECK(wanted[i].seen == 1, "%s seen %d times", wanted[i].name, wanted[i].seen);
    // Read again after rewinding.
    EQ(L(lseek, fd, 0, 0), 0);
    long again = L(getdents64, fd, A(buffer), sizeof buffer);
    CHECK(again > 0, "getdents64 after rewind gave %ld", again);
    // A buffer too small for any entry.
    static unsigned char tiny[16];
    long small = L(getdents64, fd, A(tiny), sizeof tiny);
    EQ(small, -22);
    EQ(L(getdents64, 9999, A(buffer), sizeof buffer), -9);
    EQ(L(getdents64, fd, 0, sizeof buffer), -14);  // NULL: EFAULT, as on Linux, not a fault

    // In the middle of a directory, a buffer too small for the next entry is EINVAL, as on
    // Linux, and not the end. The entry is still there for a bigger buffer.
    const char *lonely = path_of("lonely");
    EQ(L(mkdir, A(lonely), 0755), 0);
    snprintf(path, sizeof path, "%s/%s", lonely, long_name);
    long made = L(open, A(path), O_WRONLY_ | O_CREAT_, 0644);
    L(close, made);
    long lonely_fd = L(open, A(lonely), O_DIRECTORY_);
    static unsigned char sixty_four[64];
    EQ(L(getdents64, lonely_fd, A(sixty_four), 64), 48);  // "." and "..", 24 bytes each
    EQ(L(getdents64, lonely_fd, A(sixty_four), 64), -22);
    EQ(L(getdents64, lonely_fd, A(sixty_four), 64), -22);
    long rest = L(getdents64, lonely_fd, A(buffer), sizeof buffer);
    EQ(rest, (19 + 200 + 1 + 7) / 8 * 8);
    CHECK(rest > 0 && !strcmp((char *)buffer + 19, long_name), "the long entry after EINVAL");
    EQ(L(getdents64, lonely_fd, A(sixty_four), 64), 0);
    EQ(L(getdents64, lonely_fd, A(buffer), sizeof buffer), 0);
    L(close, lonely_fd);
    long file = L(openat, AT_FDCWD_, A(path_of("file.txt")), 0);
    long not_directory = L(getdents64, file, A(buffer), sizeof buffer);
    CHECK(not_directory == -20 || not_directory == -22, "getdents64 of a file gave %ld", not_directory);
    L(close, file);
    L(close, fd);
    printf("# getdents64: %d entries in %d calls of 4096 bytes; 16-byte buffer -> %ld\n", entries,
           calls, small);

    // Removing: a full directory, then an empty one.
    EQ(L(unlinkat, AT_FDCWD_, A(directory), AT_REMOVEDIR_), -39);
    snprintf(path, sizeof path, "%s/sub", directory);
    EQ(L(unlinkat, AT_FDCWD_, A(path), AT_REMOVEDIR_), 0);
    snprintf(path, sizeof path, "%s/file-000", directory);
    EQ(L(unlinkat, AT_FDCWD_, A(path), 0), 0);
    EQ(L(unlinkat, AT_FDCWD_, A(path), 0), -2);
    EQ(L(unlinkat, AT_FDCWD_, A(path), 0x4000), -22);
}

static void test_names(void) {
    const char *a = path_of("rename-a"), *b = path_of("rename-b");
    long fd = L(open, A(a), O_WRONLY_ | O_CREAT_, 0644);
    L(write, fd, A("A"), 1);
    L(close, fd);
    fd = L(open, A(b), O_WRONLY_ | O_CREAT_, 0644);
    L(write, fd, A("B"), 1);
    L(close, fd);
    EQ(L(renameat2, AT_FDCWD_, A(a), AT_FDCWD_, A(b), 1 /* NOREPLACE */), -17);
    EQ(L(renameat2, AT_FDCWD_, A(a), AT_FDCWD_, A(b), 2 /* EXCHANGE */), 0);
    char c = 0;
    fd = L(open, A(a), 0);
    L(read, fd, A(&c), 1);
    L(close, fd);
    EQ(c, 'B');
    EQ(L(renameat2, AT_FDCWD_, A(a), AT_FDCWD_, A(b), 3), -22);
    EQ(L(renameat2, AT_FDCWD_, A(a), AT_FDCWD_, A(path_of("rename-c")), 0), 0);
    EQ(L(renameat2, AT_FDCWD_, A(a), AT_FDCWD_, A(b), 0), -2);
    EQ(L(linkat, AT_FDCWD_, A(b), AT_FDCWD_, A(path_of("rename-d")), 0), 0);
    unsigned char st[144];
    EQ(L(stat, A(b), A(st)), 0);
    EQ(u64_at(st, 16), 2);

    // A Darwin AT_FDCWD (-2) is no directory on Linux.
    EQ(L(openat, -2, A("x"), 0), -9);

    char cwd[1024];
    long length = L(getcwd, A(cwd), sizeof cwd);
    EQ(length, (long)strlen(cwd) + 1);
    EQ(L(getcwd, A(cwd), 1), -34);
    EQ(L(umask, 022), 022);
}

static void test_clocks(void) {
    struct timespec t[8];
    for (int id = 0; id < 8; id++) EQ(L(clock_gettime, id, A(&t[id])), 0);
    EQ(L(clock_gettime, 100, A(&t[0])), -22);
    EQ(L(clock_gettime, -6, A(&t[0])), -22);
    time_t now = time(NULL);
    CHECK(t[0].tv_sec >= now - 2 && t[0].tv_sec <= now + 2, "realtime %ld vs %ld", (long)t[0].tv_sec, (long)now);
    // Each monotonic clock goes forward.
    int monotonic[] = {1, 4, 6, 7};
    struct timespec before[4], after[4];
    for (int i = 0; i < 4; i++) L(clock_gettime, monotonic[i], A(&before[i]));
    struct timespec sleep = {0, 20 * 1000 * 1000};
    EQ(L(nanosleep, A(&sleep), 0), 0);
    for (int i = 0; i < 4; i++) {
        L(clock_gettime, monotonic[i], A(&after[i]));
        int64_t passed = (after[i].tv_sec - before[i].tv_sec) * 1000000000ll +
                         (after[i].tv_nsec - before[i].tv_nsec);
        // The coarse clock (6) may lag by its tick.
        CHECK(passed >= (monotonic[i] == 6 ? 5000000 : 20000000) && passed < 2000000000,
              "clock %d passed %lld ns over a 20 ms sleep", monotonic[i], (long long)passed);
    }
    struct timespec resolution;
    EQ(L(clock_getres, 1, A(&resolution)), 0);
    CHECK(resolution.tv_sec == 0 && resolution.tv_nsec > 0, "resolution %ld", resolution.tv_nsec);
    // An absolute sleep on MONOTONIC.
    struct timespec start, end, until;
    L(clock_gettime, 1, A(&start));
    until = start;
    until.tv_nsec += 15 * 1000 * 1000;
    if (until.tv_nsec >= 1000000000) {
        until.tv_sec++;
        until.tv_nsec -= 1000000000;
    }
    EQ(L(clock_nanosleep, 1, 1 /* TIMER_ABSTIME */, A(&until), 0), 0);
    L(clock_gettime, 1, A(&end));
    CHECK(end.tv_sec > until.tv_sec || (end.tv_sec == until.tv_sec && end.tv_nsec >= until.tv_nsec),
          "woke before the deadline");
    struct timespec bad = {0, 1000000000};
    EQ(L(nanosleep, A(&bad), 0), -22);
    // gettimeofday's microseconds are a long.
    int64_t tv[2] = {-1, -1};
    EQ(L(gettimeofday, A(tv), 0), 0);
    CHECK(tv[1] >= 0 && tv[1] < 1000000 && tv[0] >= now - 2, "gettimeofday %lld %lld", (long long)tv[0], (long long)tv[1]);
    int64_t seconds = 0;
    long answer = L(time, A(&seconds));
    CHECK(answer == seconds && seconds >= now - 2, "time %ld %lld", answer, (long long)seconds);
    unsigned char usage[144];
    EQ(L(getrusage, 0, A(usage)), 0);
    CHECK(u64_at(usage, 8) < 1000000 && u64_at(usage, 24) < 1000000, "rusage microseconds");
    CHECK(u64_at(usage, 32) > 100 && u64_at(usage, 32) < 64 * 1024 * 1024, "maxrss %llu KiB",
          (unsigned long long)u64_at(usage, 32));
}

static void test_random(void) {
    unsigned char a[1000], b[32], c[32];
    memset(a, 0, sizeof a);
    EQ(L(getrandom, A(a), sizeof a, 0), 1000);
    int zeros = 0;
    for (int i = 0; i < 1000; i++) zeros += !a[i];
    CHECK(zeros < 30, "%d zero bytes in 1000", zeros);
    // Bytes past the first 256 are random too.
    int tail_zeros = 0;
    for (int i = 744; i < 1000; i++) tail_zeros += !a[i];
    CHECK(tail_zeros < 20, "%d zero bytes in the last 256", tail_zeros);
    EQ(L(getrandom, A(b), sizeof b, 1 /* GRND_NONBLOCK */), 32);
    EQ(L(getrandom, A(c), sizeof c, 0), 32);
    CHECK(memcmp(b, c, 32), "two draws were the same");
    EQ(L(getrandom, A(c), 0, 0), 0);
    EQ(L(getrandom, A(c), 8, 8), -22);
}

// P5.2: no futex or memory handler is left (the macOS runtime waits, wakes and maps pages in
// threads.c), so their numbers answer ENOSYS here. sched_yield stays.
static void test_gone(void) {
    EQ(L(futex, 0, 128, 7, 0), -38);
    EQ(L(mmap, 0, 16384, 3, 0x22, -1, 0), -38);
    EQ(L(munmap, 0, 16384), -38);
    EQ(L(madvise, 0, 16384, 4), -38);
    EQ(L(mremap, 0, 16384, 32768, 1), -38);
    EQ(rattle_linux_call_support(RATTLE_LINUX_SYS_mmap), 0);
    EQ(rattle_linux_call_support(RATTLE_LINUX_SYS_futex), 0);
    EQ(L(sched_yield, 0), 0);
}

static void test_process(void) {
    unsigned char mask[1024];
    memset(mask, 0xff, sizeof mask);
    long bytes = L(sched_getaffinity, 0, sizeof mask, A(mask));
    int cpus = 0;
    size_t size = sizeof cpus;
    sysctlbyname("hw.activecpu", &cpus, &size, NULL, 0);
    EQ(bytes, 8);
    int ones = 0;
    for (int i = 0; i < bytes && i < 1024; i++) ones += __builtin_popcount(mask[i]);
    EQ(ones, cpus);
    EQ(L(sched_getaffinity, 0, 4, A(mask)), -22);
    printf("# sched_getaffinity: %d CPUs\n", ones);

    EQ(L(getpid, 0), getpid());
    EQ(L(gettid, 0), getpid());
    EQ(L(getuid, 0), getuid());
    EQ(L(geteuid, 0), geteuid());
    EQ(L(getgid, 0), getgid());
    EQ(L(getppid, 0), getppid());
    uint32_t ids[3];
    EQ(L(getresuid, A(&ids[0]), A(&ids[1]), A(&ids[2])), 0);
    EQ(ids[0], getuid());
    EQ(L(getpriority, 0, 0), 20 - getpriority(PRIO_PROCESS, 0));
    EQ(L(sched_getscheduler, 0), 0);
    EQ(L(sched_get_priority_max, 1), 99);

    char names[6][65];
    EQ(L(uname, A(names)), 0);
    CHECK(!strcmp(names[0], "Darwin") && !strcmp(names[4], "arm64"), "uname %s %s", names[0], names[4]);

    unsigned char info[112];
    EQ(L(sysinfo, A(info)), 0);
    uint64_t memory = 0;
    size = sizeof memory;
    sysctlbyname("hw.memsize", &memory, &size, NULL, 0);
    EQ(u64_at(info, 32), memory);
    EQ(u32_at(info, 104), 1);
    CHECK(u64_at(info, 0) > 0, "uptime");

    uint64_t limit[2];
    EQ(L(getrlimit, 3 /* RLIMIT_STACK */, A(limit)), 0);
    struct rlimit r;
    getrlimit(RLIMIT_STACK, &r);
    EQ(limit[0], r.rlim_cur);
    EQ(L(prlimit64, 0, 7 /* RLIMIT_NOFILE */, 0, A(limit)), 0);
    getrlimit(RLIMIT_NOFILE, &r);
    EQ(limit[0], r.rlim_cur);
    EQ(L(prlimit64, 0, 4 /* RLIMIT_CORE */, 0, A(limit)), 0);
    getrlimit(RLIMIT_CORE, &r);
    EQ(limit[1], r.rlim_max == RLIM_INFINITY ? ~0ull : r.rlim_max);
    EQ(L(getrlimit, 99, A(limit)), -22);

    char name[16] = {0};
    EQ(L(prctl, 15 /* PR_SET_NAME */, A("rattle-test")), 0);
    EQ(L(prctl, 16 /* PR_GET_NAME */, A(name)), 0);
    CHECK(!strcmp(name, "rattle-test"), "thread name %s", name);
}

static void test_signals(void) {
    // SIGPIPE ignored, as the runtime's start does it.
    uint64_t action[4] = {1 /* SIG_IGN */, 0, 0, 0}, old[4];
    EQ(L(rt_sigaction, 13, A(action), 0, 8), 0);
    EQ(L(rt_sigaction, 13, 0, A(old), 8), 0);
    EQ(old[0], 1);
    EQ(L(rt_sigaction, 13, A(action), 0, 4), -22);
    EQ(L(rt_sigaction, 9, A(action), 0, 8), -22);
    uint64_t handler_[4] = {0x1234, 0, 0, 0};
    EQ(L(rt_sigaction, 10, A(handler_), 0, 8), -22);

    // Blocking SIGUSR1 (Linux's 10) shows as bit 9 of Linux's mask.
    uint64_t set = 1ull << 9, was = 0;
    EQ(L(rt_sigprocmask, 0 /* SIG_BLOCK */, A(&set), 0, 8), 0);
    EQ(L(rt_sigprocmask, 0, 0, A(&was), 8), 0);
    CHECK(was & (1ull << 9), "mask %#llx", (unsigned long long)was);
    sigset_t darwin;
    pthread_sigmask(SIG_BLOCK, NULL, &darwin);
    EQ(sigismember(&darwin, SIGUSR1), 1);
    EQ(L(rt_sigprocmask, 1 /* SIG_UNBLOCK */, A(&set), 0, 8), 0);
    pthread_sigmask(SIG_BLOCK, NULL, &darwin);
    EQ(sigismember(&darwin, SIGUSR1), 0);

    // The runtime's stack probe: a bad `how` answers EINVAL for a readable set and EFAULT for
    // an unreadable one.
    EQ(L(rt_sigprocmask, 3, A(&set), 0, 8), -22);
    void *unmapped = mmap(NULL, (size_t)getpagesize(), PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    munmap(unmapped, (size_t)getpagesize());
    long gone = (long)(uintptr_t)unmapped;
    EQ(L(rt_sigprocmask, 3, gone, 0, 8), -14);
    EQ(L(rt_sigprocmask, 3, 0, 0, 8), 0);
    EQ(L(signalfd4, -1, A(&set), 8, 0x80000), -38);
}

static void test_control(void) {
    int fds[2];
    EQ(L(pipe2, A(fds), O_CLOEXEC_ | O_NONBLOCK_), 0);
    EQ(L(fcntl, fds[0], 1), 1);
    CHECK(L(fcntl, fds[0], 3) & O_NONBLOCK_, "pipe2 O_NONBLOCK");
    char buffer[16];
    EQ(L(read, fds[0], A(buffer), sizeof buffer), -11);  // EAGAIN, Darwin's 35
    EQ(L(pipe2, A(fds), 0x1), -22);
    EQ(L(write, fds[1], A("12345"), 5), 5);
    int ready = -1;
    EQ(L(ioctl, fds[0], 0x541b /* FIONREAD */, A(&ready)), 0);
    EQ(ready, 5);
    struct { int fd; short events, revents; } p = {fds[0], 1 /* POLLIN */, 0};
    EQ(L(poll, A(&p), 1, 0), 1);
    EQ(p.revents & 1, 1);
    uint64_t set[16] = {0};
    set[fds[0] / 64] |= 1ull << (fds[0] % 64);
    int64_t timeout[2] = {0, 0};
    EQ(L(select, fds[0] + 1, A(set), 0, 0, A(timeout)), 1);
    struct timespec zero = {0, 0};
    EQ(L(ppoll, A(&p), 1, A(&zero), 0, 0), 1);

    // ioctl: a file isn't a terminal, and an unknown request is ENOTTY.
    long file = L(open, A(path_of("file.txt")), 0);
    unsigned char settings[36];
    EQ(L(ioctl, file, 0x5401 /* TCGETS */, A(settings)), -25);
    EQ(L(ioctl, file, 0x12345678, 0), -25);
    int on = 1;
    EQ(L(ioctl, fds[0], 0x5421 /* FIONBIO */, A(&on)), 0);

    // sendfile and copy_file_range, done with read and write.
    int64_t offset = 6;
    EQ(L(sendfile, fds[1], file, A(&offset), 5), 5);
    EQ(offset, 11);
    char got[16] = {0};
    EQ(L(read, fds[0], A(got), 10), 10);
    CHECK(!memcmp(got, "12345world", 10), "sendfile read %s", got);
    long target = L(openat, AT_FDCWD_, A(path_of("copy.txt")), O_RDWR_ | O_CREAT_ | O_TRUNC_, 0644);
    EQ(L(copy_file_range, file, 0, target, 0, 100, 0), 12);
    EQ(L(copy_file_range, file, 0, target, 0, 100, 0), 0);
    memset(got, 0, sizeof got);
    EQ(L(pread64, target, A(got), 12, 0), 12);
    CHECK(!memcmp(got, "hello world\n", 12), "copy_file_range wrote %s", got);
    EQ(L(close_range, 3, 2), -22);
    L(close, target);
    L(close, file);
    L(close, fds[0]);
    L(close, fds[1]);
}

// A Linux `struct sockaddr_in` for 127.0.0.1 and a port.
static void inet_address(unsigned char out[16], uint16_t port) {
    memset(out, 0, 16);
    uint16_t family = 2;
    memcpy(out, &family, 2);
    out[2] = (unsigned char)(port >> 8);
    out[3] = (unsigned char)port;
    out[4] = 127;
    out[7] = 1;
}

static void test_sockets(void) {
    // TCP on loopback.
    long server = L(socket, 2 /* AF_INET */, 1 | 02000000 /* STREAM | CLOEXEC */, 0);
    CHECK(server >= 0, "socket gave %ld", server);
    EQ(L(fcntl, server, 1), 1);
    int one = 1;
    EQ(L(setsockopt, server, 1, 2 /* SO_REUSEADDR */, A(&one), 4), 0);
    unsigned char address[128];
    inet_address(address, 0);
    EQ(L(bind, server, A(address), 16), 0);
    EQ(L(listen, server, 0xffffffffL), 0);
    unsigned char bound[128];
    uint32_t size = sizeof bound;
    EQ(L(getsockname, server, A(bound), A(&size)), 0);
    EQ(size, 16);
    EQ(u16_at(bound, 0), 2);
    uint16_t port = (uint16_t)(bound[2] << 8 | bound[3]);
    CHECK(port != 0, "port 0");
    EQ(bound[4], 127);

    long client = L(socket, 2, 1, 0);
    inet_address(address, port);
    EQ(L(connect, client, A(address), 16), 0);
    unsigned char peer[128];
    size = sizeof peer;
    long accepted = L(accept4, server, A(peer), A(&size), 02000000 | 04000);
    CHECK(accepted >= 0, "accept4 gave %ld", accepted);
    EQ(size, 16);
    EQ(u16_at(peer, 0), 2);
    EQ(L(fcntl, accepted, 1), 1);
    CHECK(L(fcntl, accepted, 3) & O_NONBLOCK_, "accept4 SOCK_NONBLOCK");
    size = sizeof peer;
    EQ(L(getpeername, client, A(peer), A(&size)), 0);
    EQ(peer[2] << 8 | peer[3], port);

    EQ(L(setsockopt, client, 6, 1 /* TCP_NODELAY */, A(&one), 4), 0);
    int value = 0;
    size = 128;
    unsigned char option[128];
    EQ(L(getsockopt, client, 6, 1, A(option), A(&size)), 0);
    EQ(size, 4);
    memcpy(&value, option, 4);
    CHECK(value != 0, "TCP_NODELAY read back %d", value);
    size = 128;
    EQ(L(getsockopt, client, 1, 4 /* SO_ERROR */, A(option), A(&size)), 0);
    EQ(u32_at(option, 0), 0);
    size = 128;
    EQ(L(getsockopt, client, 1, 3 /* SO_TYPE */, A(option), A(&size)), 0);
    EQ(u32_at(option, 0), 1);
    int64_t timeout[2] = {1, 500000};
    EQ(L(setsockopt, client, 1, 20 /* SO_RCVTIMEO */, A(timeout), 16), 0);
    size = 128;
    EQ(L(getsockopt, client, 1, 20, A(option), A(&size)), 0);
    EQ(size, 16);
    EQ(u64_at(option, 0), 1);
    EQ(u64_at(option, 8), 500000);
    EQ(L(setsockopt, client, 6, 4 /* TCP_KEEPIDLE */, A(&one), 4), 0);
    EQ(L(setsockopt, client, 6, 12 /* TCP_QUICKACK */, A(&one), 4), -92);

    EQ(L(sendto, client, A("ping"), 4, 0x4000 /* MSG_NOSIGNAL */, 0, 0), 4);
    char got[8] = {0};
    long received = -11;
    for (int tries = 0; tries < 1000 && received == -11; tries++) {
        received = L(recvfrom, accepted, A(got), sizeof got, 0, 0, 0);
        if (received == -11) usleep(1000);
    }
    EQ(received, 4);
    CHECK(!memcmp(got, "ping", 4), "recvfrom read %s", got);
    EQ(L(recvfrom, accepted, A(got), sizeof got, 0x40 /* MSG_DONTWAIT */, 0, 0), -11);
    EQ(L(shutdown, client, 1 /* SHUT_WR */), 0);
    L(close, accepted);
    L(close, client);
    L(close, server);

    // A refused connection.
    long lonely = L(socket, 2, 1, 0);
    inet_address(address, port);
    EQ(L(connect, lonely, A(address), 16), -111);
    L(close, lonely);
    EQ(L(socket, 16 /* AF_NETLINK */, 3, 0), -97);
    EQ(L(connect, 12345, A(address), 16), -9);

    // UDP on IPv6 loopback, with addresses both ways.
    long u = L(socket, 10 /* AF_INET6 */, 2 /* DGRAM */, 0);
    CHECK(u >= 0, "AF_INET6 socket gave %ld", u);
    unsigned char six[28];
    memset(six, 0, sizeof six);
    uint16_t family = 10;
    memcpy(six, &family, 2);
    six[23] = 1;  // ::1
    EQ(L(bind, u, A(six), 28), 0);
    size = sizeof bound;
    EQ(L(getsockname, u, A(bound), A(&size)), 0);
    EQ(size, 28);
    EQ(u16_at(bound, 0), 10);
    EQ(bound[23], 1);
    EQ(L(sendto, u, A("udp6"), 4, 0, A(bound), 28), 4);
    memset(peer, 0, sizeof peer);
    size = sizeof peer;
    memset(got, 0, sizeof got);
    EQ(L(recvfrom, u, A(got), sizeof got, 0, A(peer), A(&size)), 4);
    EQ(size, 28);
    EQ(u16_at(peer, 0), 10);
    CHECK(!memcmp(peer + 2, bound + 2, 2), "recvfrom port");
    int ttl = 0;
    size = 128;
    EQ(L(getsockopt, u, 41, 26 /* IPV6_V6ONLY */, A(option), A(&size)), 0);
    (void)ttl;
    L(close, u);

    // IPv4 options that std sets.
    long v4 = L(socket, 2, 2, 0);
    int hops = 9;
    EQ(L(setsockopt, v4, 0, 2 /* IP_TTL */, A(&hops), 4), 0);
    size = 128;
    EQ(L(getsockopt, v4, 0, 2, A(option), A(&size)), 0);
    EQ(u32_at(option, 0), 9);
    EQ(L(setsockopt, v4, 0, 33 /* IP_MULTICAST_TTL */, A(&hops), 4), 0);
    size = 128;
    EQ(L(getsockopt, v4, 0, 33, A(option), A(&size)), 0);
    EQ(size, 4);
    EQ(u32_at(option, 0), 9);
    EQ(L(setsockopt, v4, 1, 6 /* SO_BROADCAST */, A(&one), 4), 0);
    L(close, v4);

    // AF_UNIX: a pair, the peer's credentials, and a descriptor passed with SCM_RIGHTS.
    int pair[2];
    EQ(L(socketpair, 1, 1 | 02000000, 0, A(pair)), 0);
    EQ(L(fcntl, pair[0], 1), 1);
    size = 128;
    EQ(L(getsockopt, pair[0], 1, 17 /* SO_PEERCRED */, A(option), A(&size)), 0);
    EQ(size, 12);
    EQ(u32_at(option, 0), getpid());
    EQ(u32_at(option, 4), getuid());

    long passed = L(open, A(path_of("file.txt")), 0);
    struct iovec part = {"m", 1};
    unsigned char control[24];
    memset(control, 0, sizeof control);
    uint64_t length = 20;
    int32_t level = 1, type = 1, descriptor = (int32_t)passed;
    memcpy(control, &length, 8);
    memcpy(control + 8, &level, 4);
    memcpy(control + 12, &type, 4);
    memcpy(control + 16, &descriptor, 4);
    struct { uint64_t name; uint32_t name_size, pad; uint64_t iov, iov_count, control, control_size;
             int32_t flags, pad2; } message = {0, 0, 0, A(&part), 1, A(control), 24, 0, 0};
    EQ(L(sendmsg, pair[0], A(&message), 0x4000), 1);
    char byte = 0;
    struct iovec in = {&byte, 1};
    unsigned char back[64];
    memset(back, 0, sizeof back);
    struct { uint64_t name; uint32_t name_size, pad; uint64_t iov, iov_count, control, control_size;
             int32_t flags, pad2; } reply = {0, 0, 0, A(&in), 1, A(back), sizeof back, 0, 0};
    EQ(L(recvmsg, pair[1], A(&reply), 0x40000000 /* MSG_CMSG_CLOEXEC */), 1);
    EQ(byte, 'm');
    EQ(reply.control_size, 24);
    EQ(u64_at(back, 0), 20);
    EQ(u32_at(back, 8), 1);
    EQ(u32_at(back, 12), 1);
    int32_t received_fd = (int32_t)u32_at(back, 16);
    CHECK(received_fd >= 0 && received_fd != descriptor, "received fd %d", received_fd);
    EQ(L(fcntl, received_fd, 1), 1);
    char first[6] = {0};
    EQ(L(pread64, received_fd, A(first), 5, 0), 5);
    CHECK(!strcmp(first, "hello"), "the passed file read %s", first);
    L(close, received_fd);
    L(close, passed);
    L(close, pair[0]);
    L(close, pair[1]);

    // A named AF_UNIX socket.
    long listener = L(socket, 1, 1, 0);
    unsigned char un[110];
    memset(un, 0, sizeof un);
    family = 1;
    memcpy(un, &family, 2);
    const char *socket_path = path_of("sock");
    unlink(socket_path);
    snprintf((char *)un + 2, 108, "%s", socket_path);
    long un_size = 2 + (long)strlen(socket_path) + 1;
    long bind_result = L(bind, listener, A(un), un_size);
    if (strlen(socket_path) < 104) {
        EQ(bind_result, 0);
        size = sizeof bound;
        EQ(L(getsockname, listener, A(bound), A(&size)), 0);
        EQ(u16_at(bound, 0), 1);
        CHECK(!strcmp((char *)bound + 2, socket_path), "unix name %s", bound + 2);
        EQ(size, un_size);
    } else {
        EQ(bind_result, -36);
    }
    unsigned char abstract[16] = {1, 0, 0, 'x'};
    EQ(L(bind, listener, A(abstract), 4), -22);
    L(close, listener);
}

// The shim knows every number that the runtime's table lists.
static void test_coverage(void) {
    static const struct { const char *name; long number; } table[] = {
#include "calls.inc"
    };
    int emulated = 0, enosys = 0;
    for (size_t i = 0; i < sizeof table / sizeof *table; i++) {
        const char *name = rattle_linux_call_name(table[i].number);
        CHECK(name != NULL, "%s (%ld) has no entry", table[i].name, table[i].number);
    }
    long runtime[] = {9, 11, 13, 14, 24, 25, 28, 56, 60, 97, 99, 202, 228, 231, 328};
    for (size_t i = 0; i < sizeof runtime / sizeof *runtime; i++)
        CHECK(rattle_linux_call_name(runtime[i]) != NULL, "runtime call %ld", runtime[i]);
    for (long n = 0; n < RATTLE_LINUX_SYS_LIMIT; n++) {
        int support = rattle_linux_call_support(n);
        if (support == 1) emulated++;
        if (support == 0) enosys++;
    }
    printf("# coverage: %zu std names checked; %d numbers emulated, %d answer ENOSYS\n",
           sizeof table / sizeof *table, emulated, enosys);
    EQ(rattle_linux_call_support(499), -1);
    EQ(rattle_linux_call(0, 0, 0, 0, 0, 0, 499), -38);
    EQ(rattle_linux_call(0, 0, 0, 0, 0, 0, -1), -38);
}

// In a child with RATTLE_SHIM_LOG=1: three calls that answer ENOSYS, one refused request.
static int log_child(void) {
    L(statx, AT_FDCWD_, A("."), 0, 0xfff, A(scratch));
    L(epoll_create1, 0);
    rattle_linux_call(0, 0, 0, 0, 0, 0, 499);
    L(ioctl, 0, 0x12345678, 0);
    L(getpid, 0);
    return 0;
}

static void test_log(const char *self) {
    int out[2];
    pipe(out);
    posix_spawn_file_actions_t actions;
    posix_spawn_file_actions_init(&actions);
    posix_spawn_file_actions_adddup2(&actions, out[1], 2);
    posix_spawn_file_actions_addclose(&actions, out[0]);
    char *argv[] = {(char *)self, "--log-child", scratch, NULL};
    char *envp[] = {"RATTLE_SHIM_LOG=1", NULL};
    pid_t child;
    EQ(posix_spawn(&child, self, &actions, NULL, argv, envp), 0);
    close(out[1]);
    char text[4096] = {0};
    size_t used = 0;
    ssize_t n;
    while ((n = read(out[0], text + used, sizeof text - 1 - used)) > 0) used += (size_t)n;
    close(out[0]);
    int status = 0;
    waitpid(child, &status, 0);
    EQ(WIFEXITED(status) && WEXITSTATUS(status) == 0, 1);
    CHECK(strstr(text, "rattle-shim: ENOSYS statx (332)"), "log: %s", text);
    CHECK(strstr(text, "rattle-shim: ENOSYS epoll_create1 (291)"), "log: %s", text);
    CHECK(strstr(text, "rattle-shim: ENOSYS unknown (499)"), "log: %s", text);
    CHECK(strstr(text, "rattle-shim: unsupported ioctl (16)"), "log: %s", text);
    CHECK(!strstr(text, "getpid"), "log names a call that worked: %s", text);
    printf("# RATTLE_SHIM_LOG=1 output:\n");
    for (char *line = strtok(text, "\n"); line; line = strtok(NULL, "\n")) printf("#   %s\n", line);
}

// exit_group keeps the low byte of the status, as Linux does.
static void test_exit(const char *self) {
    char *argv[] = {(char *)self, "--exit-child", scratch, NULL};
    pid_t child;
    EQ(posix_spawn(&child, self, NULL, NULL, argv, environ), 0);
    int status = 0;
    waitpid(child, &status, 0);
    EQ(WIFEXITED(status), 1);
    EQ(WEXITSTATUS(status), 300 & 0xff);
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);  // a crash still shows the lines before it
    const char *base = argc > 2 ? argv[2] : argc > 1 ? argv[1] : getenv("TMPDIR");
    if (argc > 1 && !strcmp(argv[1], "--exit-child")) {
        L(exit_group, 300);
        return 1;
    }
    if (argc > 1 && !strcmp(argv[1], "--log-child")) {
        snprintf(scratch, sizeof scratch, "%s", base);
        return log_child();
    }
    snprintf(scratch, sizeof scratch, "%s/shim-test-XXXXXX", base ? base : "/tmp");
    if (!mkdtemp(scratch)) {
        perror("mkdtemp");
        return 2;
    }
    signal(SIGPIPE, SIG_IGN);
    printf("# errno_map\n");
    test_errno_map();
    printf("# files\n");
    test_files();
    printf("# status\n");
    test_status();
    printf("# directories\n");
    test_directories();
    printf("# names\n");
    test_names();
    printf("# clocks\n");
    test_clocks();
    printf("# random\n");
    test_random();
    printf("# gone\n");
    test_gone();
    printf("# process\n");
    test_process();
    printf("# signals\n");
    test_signals();
    printf("# control\n");
    test_control();
    printf("# sockets\n");
    test_sockets();
    printf("# coverage\n");
    test_coverage();
    printf("# log\n");
    test_log(argv[0]);
    printf("# exit\n");
    test_exit(argv[0]);
    printf("%d checks, %d failed (scratch %s)\n", checks, failures, scratch);
    return failures ? 1 : 0;
}
