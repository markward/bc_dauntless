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
    std::lock_guard<std::mutex> lock(mutex_);
    jobs_.push_back(std::move(job));
}

void GpuQueue::defer_free(std::function<void()> free_fn) {
    std::lock_guard<std::mutex> lock(mutex_);
    frees_.push_back(Free{published_, std::move(free_fn)});
}

void GpuQueue::note_published(std::uint64_t serial) {
    std::lock_guard<std::mutex> lock(mutex_);
    published_ = serial;
}

void GpuQueue::note_retired(std::uint64_t serial) {
    std::lock_guard<std::mutex> lock(mutex_);
    retired_ = serial;
}

std::size_t GpuQueue::drain() {
    std::size_t ran = 0;
    // Jobs first, until none are left: a job may push another (FIFO keeps
    // them in order), and a free handed over this drain may name an object
    // a job above just created.
    for (;;) {
        std::deque<std::function<void()>> jobs;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            jobs.swap(jobs_);
        }
        if (jobs.empty()) break;
        for (auto& job : jobs) {
            run_logged(job, "upload job");
            ++ran;
        }
    }
    // Then the frees whose packet has retired. Serials only grow, so the
    // eligible ones are a prefix of the queue.
    std::deque<Free> due;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        while (!frees_.empty() && frees_.front().serial <= retired_) {
            due.push_back(std::move(frees_.front()));
            frees_.pop_front();
        }
    }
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
