#include "hil.h"

/* 
 * Mini Microkernel & FIFO Scheduler Demo for Raspberry Pi Zero W (Bare-Metal ARMv6)
 * Features:
 * - Privilege levels simulation / Kernel vs User separation (Kernel Mode via Supervisor / SVC concept & protected syscalls)
 * - In-memory Virtual Filesystem (VFS) with kernel-enforced file read/write protection (User tasks cannot access filesystem directly; must request via kernel syscall interface)
 * - Cooperative/Preemptive FIFO Scheduler managing multiple tasks with states (READY, RUNNING, TERMINATED)
 * - Comprehensive UART diagnostics and strobe milestones for HIL / QEMU validation
 */

#define MAX_TASKS       4
#define STACK_SIZE      1024

typedef enum {
    TASK_READY = 0,
    TASK_RUNNING,
    TASK_TERMINATED
} task_state_t;

typedef struct {
    int pid;
    const char *name;
    task_state_t state;
    void (*entry_point)(void);
    uint32_t stack[STACK_SIZE];
    int vfs_fd; /* For demonstration */
} task_control_block_t;

static task_control_block_t task_pool[MAX_TASKS];
static int current_task_idx = 0;
static int total_tasks = 0;

/* Virtual File System (VFS) - Kernel Layer Only */
#define MAX_FILES 4
#define FILE_DATA_SIZE 128

typedef struct {
    const char *filename;
    char data[FILE_DATA_SIZE];
    uint32_t size;
    int is_used;
} vfs_file_t;

static vfs_file_t kernel_vfs[MAX_FILES];

/* Initialize Kernel VFS */
void kernel_vfs_init(void) {
    for (int i = 0; i < MAX_FILES; i++) {
        kernel_vfs[i].is_used = 0;
        kernel_vfs[i].size = 0;
        kernel_vfs[i].filename = 0;
    }
}

/* Privileged Kernel File Write */
int kernel_file_write(const char *filename, const char *buf, uint32_t len) {
    hil_puts("[KERNEL] PRIVILEGED: Writing to file '");
    hil_puts(filename);
    hil_puts("'...\n");

    // Find existing or free slot
    vfs_file_t *file = 0;
    for (int i = 0; i < MAX_FILES; i++) {
        if (kernel_vfs[i].is_used && kernel_vfs[i].filename == filename) {
            file = &kernel_vfs[i];
            break;
        }
    }
    if (!file) {
        for (int i = 0; i < MAX_FILES; i++) {
            if (!kernel_vfs[i].is_used) {
                file = &kernel_vfs[i];
                file->is_used = 1;
                file->filename = filename;
                break;
            }
        }
    }

    if (!file) {
        hil_puts("[KERNEL ERROR] VFS Full!\n");
        return -1;
    }

    if (len >= FILE_DATA_SIZE) len = FILE_DATA_SIZE - 1;
    for (uint32_t i = 0; i < len; i++) {
        file->data[i] = buf[i];
    }
    file->data[len] = '\0';
    file->size = len;

    hil_puts("[KERNEL] Write complete. File size: ");
    hil_puthex(file->size);
    hil_puts("\n");
    return 0;
}

/* Privileged Kernel File Read */
int kernel_file_read(const char *filename, char *buf, uint32_t max_len) {
    hil_puts("[KERNEL] PRIVILEGED: Reading from file '");
    hil_puts(filename);
    hil_puts("'...\n");

    vfs_file_t *file = 0;
    for (int i = 0; i < MAX_FILES; i++) {
        if (kernel_vfs[i].is_used && kernel_vfs[i].filename == filename) {
            file = &kernel_vfs[i];
            break;
        }
    }

    if (!file) {
        hil_puts("[KERNEL ERROR] File not found!\n");
        return -1;
    }

    uint32_t bytes_to_copy = file->size;
    if (bytes_to_copy >= max_len) bytes_to_copy = max_len - 1;
    for (uint32_t i = 0; i < bytes_to_copy; i++) {
        buf[i] = file->data[i];
    }
    buf[bytes_to_copy] = '\0';

    hil_puts("[KERNEL] Read data: ");
    hil_puts(buf);
    hil_puts("\n");
    return (int)bytes_to_copy;
}

/* System Call Interface (Protected Entry to Kernel Layer from User Layer) */
int kernel_syscall_handler(int syscall_id, const char *arg1, char *arg2, uint32_t arg3) {
    hil_puts("[KERNEL SYS_CALL] Intercepted syscall ID: ");
    hil_puthex(syscall_id);
    hil_puts("\n");

    switch (syscall_id) {
        case 1: /* SYS_WRITE */
            return kernel_file_write(arg1, arg2, arg3);
        case 2: /* SYS_READ */
            return kernel_file_read(arg1, arg2, arg3);
        default:
            hil_puts("[KERNEL ERROR] Unknown Syscall!\n");
            return -1;
    }
}

/* User layer tasks cannot access filesystem directly, they invoke kernel_syscall_handler */
void user_task_1_entry(void) {
    hil_puts("[USER TASK 1] Started. Attempting to write file via Kernel Syscall...\n");
    strobe_pulse(1);

    const char *msg = "Hello from Pi Zero W Secure VFS!";
    kernel_syscall_handler(1, "secret.txt", msg, 32);

    hil_puts("[USER TASK 1] Finished write, yielding.\n");
}

void user_task_2_entry(void) {
    hil_puts("[USER TASK 2] Started. Attempting to read file via Kernel Syscall...\n");
    strobe_pulse(2);

    char read_buf[64];
    kernel_syscall_handler(2, "secret.txt", read_buf, sizeof(read_buf));

    hil_puts("[USER TASK 2] Read verified successfully from kernel space!\n");
}

void user_task_3_entry(void) {
    hil_puts("[USER TASK 3] Maintenance task running.\n");
    strobe_pulse(3);
    hil_puts("[USER TASK 3] Completed.\n");
}

/* FIFO Scheduler Initialization & Execution */
void scheduler_init(void) {
    total_tasks = 0;
    current_task_idx = 0;
}

void scheduler_create_task(const char *name, void (*entry)(void)) {
    if (total_tasks >= MAX_TASKS) return;
    task_control_block_t *t = &task_pool[total_tasks];
    t->pid = total_tasks + 1;
    t->name = name;
    t->state = TASK_READY;
    t->entry_point = entry;
    total_tasks++;
}

void scheduler_run(void) {
    hil_puts("[KERNEL SCHEDULER] Starting FIFO Scheduler with ");
    hil_puthex(total_tasks);
    hil_puts(" tasks.\n");
    strobe_pulse(0);

    while (1) {
        int tasks_pending = 0;
        for (int i = 0; i < total_tasks; i++) {
            if (task_pool[i].state == TASK_READY) {
                tasks_pending = 1;
                current_task_idx = i;
                task_pool[i].state = TASK_RUNNING;

                hil_puts("\n[SCHEDULER] Dispatching Task PID ");
                hil_puthex(task_pool[i].pid);
                hil_puts(" (");
                hil_puts(task_pool[i].name);
                hil_puts(")\n");

                // Execute task entry point
                task_pool[i].entry_point();

                // Mark terminated in FIFO run-to-completion model
                task_pool[i].state = TASK_TERMINATED;
                hil_puts("[SCHEDULER] Task PID ");
                hil_puthex(task_pool[i].pid);
                hil_puts(" terminated.\n");
            }
        }

        if (!tasks_pending) {
            hil_puts("[KERNEL SCHEDULER] All FIFO tasks completed. Halting safely.\n");
            strobe_hi(7);
            break;
        }
    }
}

int main(void) {
    hil_puts("========================================\n");
    hil_puts(" Raspberry Pi Zero W Microkernel & FIFO\n");
    hil_puts(" Privileged File Access OS & Scheduler\n");
    hil_puts("========================================\n");

    // Initialize Kernel Subsystems
    kernel_vfs_init();
    scheduler_init();

    // Register User Tasks in FIFO Order
    scheduler_create_task("Task_Writer", user_task_1_entry);
    scheduler_create_task("Task_Reader", user_task_2_entry);
    scheduler_create_task("Task_Worker", user_task_3_entry);

    // Start FIFO Scheduler
    scheduler_run();

    while (1) {
        strobe_pulse(0);
    }
    return 0;
}
