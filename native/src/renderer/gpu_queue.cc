#include "renderer/gpu_queue.h"

#include <cstdio>
#include <exception>
#include <utility>

namespace renderer {

namespace {

// A failed upload (GlUploadError) or free must not take the frame down or
// strand the work queued behind it: log it and carry on, as a load failure
// at call time is logged and survived today.
void run_logged(const std::function<void()>& fn, const char* what) {
    try {
        fn();
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[gpu-queue] %s failed: %s\n", what, e.what());
    } catch (...) {
        std::fprintf(stderr, "[gpu-queue] %s failed\n", what);
    }
}

}  // namespace

void GpuQueue::push(std::function<void()> job) {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        jobs_.push_back(std::move(job));
    }
    work_.notify_all();
}

bool GpuQueue::push_if_open(std::function<void()> job) {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (closed_) return false;
        jobs_.push_back(std::move(job));
    }
    work_.notify_all();
    return true;
}

void GpuQueue::close() {
    std::lock_guard<std::mutex> lock(mutex_);
    closed_ = true;
}

void GpuQueue::reopen() {
    std::lock_guard<std::mutex> lock(mutex_);
    closed_ = false;
}

void GpuQueue::kick() {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        kicked_ = true;
    }
    work_.notify_all();
}

bool GpuQueue::wait_for_work(std::chrono::nanoseconds timeout) {
    std::unique_lock<std::mutex> lock(mutex_);
    const bool woke =
        work_.wait_for(lock, timeout, [this] { return kicked_ || !jobs_.empty(); });
    kicked_ = false;
    return woke;
}

void GpuQueue::defer_free(std::function<void()> free_fn) {
    std::lock_guard<std::mutex> lock(mutex_);
    frees_.push_back(Free{published_, std::move(free_fn)});
}

void GpuQueue::note_published(std::uint64_t serial) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (serial > published_) published_ = serial;
}

void GpuQueue::note_retired(std::uint64_t serial) {
    std::lock_guard<std::mutex> lock(mutex_);
    retired_ = serial;
}

std::size_t GpuQueue::drain() {
    std::size_t ran = 0;
    // Jobs first, until none are left: a job may push another (FIFO keeps
    // them in order). The due frees are taken under the SAME lock that sees
    // no job left: a free is only ever handed over after its object's upload
    // job (the owner pushes the job when it is made, the free when it dies),
    // so a free taken here has its job already run. Taking them under a
    // second lock would let another thread push job J and then its free F in
    // between, and F would run first, delete names J had not created yet,
    // and leak J's object.
    std::deque<Free> due;
    for (;;) {
        std::deque<std::function<void()>> jobs;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            if (jobs_.empty()) {
                // Serials only grow, so the eligible frees are a prefix.
                while (!frees_.empty() && frees_.front().serial <= retired_) {
                    due.push_back(std::move(frees_.front()));
                    frees_.pop_front();
                }
                break;
            }
            jobs.swap(jobs_);
        }
        for (auto& job : jobs) {
            run_logged(job, "upload job");
            ++ran;
        }
    }
    if (between_phases_hook_) between_phases_hook_();
    for (auto& f : due) {
        run_logged(f.fn, "deferred free");
        ++ran;
    }
    return ran;
}

void GpuQueue::drain_all_for_shutdown() {
    for (;;) {
        std::deque<std::function<void()>> jobs;
        std::deque<Free> frees;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            jobs.swap(jobs_);
            frees.swap(frees_);
        }
        if (jobs.empty() && frees.empty()) break;
        for (auto& job : jobs) run_logged(job, "upload job");
        for (auto& f : frees) run_logged(f.fn, "deferred free");
    }
}

void GpuQueue::set_between_phases_hook_for_test(std::function<void()> hook) {
    between_phases_hook_ = std::move(hook);
}

bool GpuQueue::has_due_work() const {
    std::lock_guard<std::mutex> lock(mutex_);
    // Serials only grow, so the front free is the first to fall due.
    return !jobs_.empty() || (!frees_.empty() && frees_.front().serial <= retired_);
}

std::size_t GpuQueue::pending_jobs() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return jobs_.size();
}

std::size_t GpuQueue::pending_frees() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return frees_.size();
}

GpuQueue& gpu_queue() {
    static GpuQueue q;
    return q;
}

}  // namespace renderer
