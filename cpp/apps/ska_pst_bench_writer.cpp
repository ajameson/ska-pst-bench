/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 *
 * ska_pst_bench_writer: stream synthetic SKA CBF/PSR data and weights into
 * the two ring buffers created by ska_pst_bench_smrb, one thread per ring.
 */

#include "ska/pst/bench/AsciiHeader.h"
#include "ska/pst/bench/RingBuffer.h"
#include "ska/pst/bench/SkaLayout.h"
#include "ska/pst/bench/StreamWriter.h"

#include <unistd.h>

#include <atomic>
#include <cmath>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <future>
#include <iomanip>
#include <iostream>
#include <string>
#include <thread>

using namespace ska::pst::bench;

namespace {

  std::atomic<bool> stop_requested{false};

  extern "C" void on_signal(int /*signum*/)
  {
    stop_requested.store(true);
  }

  void usage()
  {
    std::cout << "Usage: ska_pst_bench_writer [options] -f data_header\n"
                 "Write a synthetic SKA data stream and its weights stream into two ring buffers,\n"
                 "one thread each. Every buffer of both rings is filled before the headers are\n"
                 "written and READY is printed; after that, blocks are only marked full.\n\n"
                 "  -f file     data stream header (the one given to ska_pst_bench_smrb)\n"
                 "  -k key      data ring buffer key [default a000]\n"
                 "  -K key      weights ring buffer key [default a010]\n"
                 "  -t seconds  duration of data to write [default 60]\n"
                 "  -R factor   pace at factor x real time; 0 = as fast as the reader allows [default 0]\n"
                 "  -s scale    scale factor written to every packet [default 1.0]\n"
                 "  -w weight   relative weight written for every channel [default 1]\n"
                 "  -h          print this help\n";
  }

  // Each weights packet: a float scale factor then nweights uint16 weights
  void fill_weights(char* buffer, uint64_t nheaps, const SkaLayout& layout, float scale, uint16_t weight)
  {
    const uint64_t npackets = nheaps * layout.packets_per_heap();
    const uint64_t nweights = layout.packet_weights_bytes() / SkaLayout::weight_nbyte;
    for (uint64_t ipacket = 0; ipacket < npackets; ipacket++)
    {
      char* packet = buffer + ipacket * layout.weights_packet_stride(); // NOLINT
      std::memcpy(packet, &scale, sizeof(scale));
      auto* weights = reinterpret_cast<uint16_t*>(packet + SkaLayout::scale_nbyte); // NOLINT
      std::fill(weights, weights + nweights, weight); // NOLINT
    }
  }

  void report(const StreamWriter& writer, const WriterStats& stats)
  {
    std::cerr << std::fixed << std::setprecision(3) << writer.get_name() << ": blocks=" << stats.blocks
              << " bytes=" << stats.bytes << " elapsed=" << stats.elapsed_s << "s waiting_for_reader="
              << stats.wait_s << "s" << std::endl;
  }

} // namespace

int main(int argc, char* argv[]) try
{
  std::string header_file;
  std::string data_key = "a000";
  std::string weights_key = "a010";
  double seconds = 60; // NOLINT
  double realtime_factor = 0;
  float scale = 1.0;
  uint16_t weight = 1;

  int c = 0;
  while ((c = getopt(argc, argv, "f:k:K:t:R:s:w:h")) != -1)
  {
    switch (c)
    {
      case 'f': header_file = optarg; break;
      case 'k': data_key = optarg; break;
      case 'K': weights_key = optarg; break;
      case 't': seconds = std::stod(optarg); break;
      case 'R': realtime_factor = std::stod(optarg); break;
      case 's': scale = std::stof(optarg); break;
      case 'w': weight = static_cast<uint16_t>(std::stoul(optarg)); break;
      case 'h': usage(); return EXIT_SUCCESS;
      default: usage(); return EXIT_FAILURE;
    }
  }
  if (header_file.empty() || seconds <= 0 || realtime_factor < 0)
  {
    usage();
    return EXIT_FAILURE;
  }

  struct sigaction action{};
  action.sa_handler = on_signal;
  sigaction(SIGINT, &action, nullptr);
  sigaction(SIGTERM, &action, nullptr);

  const auto input = AsciiHeader::from_file(header_file);
  const SkaLayout layout(input);
  const std::string data_header = layout.make_data_header(input).raw();
  const std::string weights_header = layout.make_weights_header(input).raw();
  const auto total_heaps = static_cast<uint64_t>(std::ceil(seconds / layout.heap_seconds()));

  StreamWriter data(parse_key(data_key), "data", layout.data_heap_bytes());
  StreamWriter weights(parse_key(weights_key), "weights", layout.weights_heap_bytes());
  if (data.get_heaps_per_block() != weights.get_heaps_per_block())
  {
    throw std::runtime_error("data and weights rings hold different numbers of heaps per block (" +
                             std::to_string(data.get_heaps_per_block()) + " vs " +
                             std::to_string(weights.get_heaps_per_block()) + ")");
  }
  std::cerr << "writing " << total_heaps << " heaps (" << total_heaps * layout.heap_seconds() << " s), "
            << data.get_heaps_per_block() << " heaps per block" << std::endl;

  // 1. Fill every buffer of both rings before any header exists, so a reader
  //    cannot start and the cost of generating data is outside the benchmark.
  //    The two rings are filled concurrently.
  auto data_fill = std::async(std::launch::async, [&] {
    return data.prefill([&](char* buf, uint64_t n) { std::memset(buf, 0, n * layout.data_heap_bytes()); });
  });
  auto weights_fill = std::async(std::launch::async, [&] {
    return weights.prefill([&](char* buf, uint64_t n) { fill_weights(buf, n, layout, scale, weight); });
  });
  const double data_fill_s = data_fill.get();
  const double weights_fill_s = weights_fill.get();
  std::cerr << std::fixed << std::setprecision(3) << "prefilled data in " << data_fill_s << "s, weights in "
            << weights_fill_s << "s" << std::endl;

  // 2. Write both headers. From here a reader can start.
  data.write_header(data_header);
  weights.write_header(weights_header);

  // a controlling process starts the reader (dspsr) after this line
  std::cout << "READY" << std::endl;

  // 3. Mark blocks full. A common start time keeps the two streams in step.
  const std::chrono::duration<double> heap_period(realtime_factor > 0 ? layout.heap_seconds() / realtime_factor : 0);
  const auto start = std::chrono::steady_clock::now();

  WriterStats data_stats;
  WriterStats weights_stats;
  std::exception_ptr data_error;
  std::exception_ptr weights_error;

  std::thread data_thread([&] {
    try
    {
      data_stats = data.run(total_heaps, start, heap_period, stop_requested);
    }
    catch (...)
    {
      data_error = std::current_exception();
      stop_requested.store(true);
    }
  });

  std::thread weights_thread([&] {
    try
    {
      weights_stats = weights.run(total_heaps, start, heap_period, stop_requested);
    }
    catch (...)
    {
      weights_error = std::current_exception();
      stop_requested.store(true);
    }
  });

  data_thread.join();
  weights_thread.join();

  for (const auto& error : {data_error, weights_error})
  {
    if (error)
    {
      std::rethrow_exception(error);
    }
  }
  report(data, data_stats);
  report(weights, weights_stats);
  return stop_requested.load() ? EXIT_FAILURE : EXIT_SUCCESS;
}
catch (const std::exception& exc)
{
  std::cerr << "ska_pst_bench_writer: " << exc.what() << std::endl;
  return EXIT_FAILURE;
}
