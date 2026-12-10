/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 *
 * ska_pst_bench_smrb: create the data and weights ring buffers for an SKA
 * CBF/PSR stream, hold them until SIGINT/SIGTERM, then destroy them.
 */

#include "ska/pst/bench/AsciiHeader.h"
#include "ska/pst/bench/RingBuffer.h"
#include "ska/pst/bench/SkaLayout.h"

#include <unistd.h>

#include <csignal>
#include <cstdlib>
#include <iostream>
#include <string>

using namespace ska::pst::bench;

namespace {

  void usage()
  {
    std::cout << "Usage: ska_pst_bench_smrb [options] -f data_header\n"
                 "Create data and weights ring buffers sized for the SKA stream described by\n"
                 "data_header, print READY, and destroy them on SIGINT or SIGTERM.\n\n"
                 "  -f file   data stream header (NCHAN, NBIT, TSAMP, UDP_NSAMP, UDP_NCHAN, WT_NSAMP...)\n"
                 "  -k key    data ring buffer key [default a000]\n"
                 "  -K key    weights ring buffer key [default a010]\n"
                 "  -n nbufs  number of buffers in each ring [default 16]\n"
                 "  -b bytes  minimum data buffer size; rounded up to whole heaps [default 33554432]\n"
                 "  -r num    number of readers [default 1]\n"
                 "  -g id     allocate the data buffers on this CUDA device [default host]\n"
                 "  -L        do not lock the rings in RAM [default: locked]\n"
                 "  -P        do not page the rings into RAM [default: paged]\n"
                 "  -H        print the derived data and weights headers and sizes, then exit\n"
                 "  -x        only destroy existing rings with these keys, then exit\n"
                 "  -h        print this help\n";
  }

} // namespace

int main(int argc, char* argv[]) try
{
  std::string header_file;
  std::string data_key = "a000";
  std::string weights_key = "a010";
  RingBufferConfig base;
  uint64_t min_block_bytes = 33554432; // NOLINT
  bool print_only = false;
  bool destroy_only = false;

  int c = 0;
  while ((c = getopt(argc, argv, "f:k:K:n:b:r:g:LPHxh")) != -1)
  {
    switch (c)
    {
      case 'f': header_file = optarg; break;
      case 'k': data_key = optarg; break;
      case 'K': weights_key = optarg; break;
      case 'n': base.nbufs = std::stoull(optarg); break;
      case 'b': min_block_bytes = std::stoull(optarg); break;
      case 'r': base.nreaders = std::stoul(optarg); break;
      case 'g': base.device_id = std::stoi(optarg); break;
      case 'L': base.lock = false; break;
      case 'P': base.page = false; break;
      case 'H': print_only = true; break;
      case 'x': destroy_only = true; break;
      case 'h': usage(); return EXIT_SUCCESS;
      default: usage(); return EXIT_FAILURE;
    }
  }

  RingBufferConfig data_config = base;
  RingBufferConfig weights_config = base;
  data_config.key = parse_key(data_key);
  weights_config.key = parse_key(weights_key);
  // each ring is a data block at key and a header block at key + 1
  if (data_config.key == weights_config.key || data_config.key + 1 == weights_config.key ||
      weights_config.key + 1 == data_config.key)
  {
    throw std::invalid_argument("data and weights keys must differ by at least 2");
  }

  if (destroy_only)
  {
    for (const auto key : {data_config.key, weights_config.key})
    {
      if (RingBuffer::destroy_existing(key))
      {
        std::cerr << "destroyed ring buffer " << std::hex << key << std::dec << std::endl;
      }
    }
    return EXIT_SUCCESS;
  }

  if (header_file.empty())
  {
    usage();
    return EXIT_FAILURE;
  }

  const auto header = AsciiHeader::from_file(header_file);
  const SkaLayout layout(header);
  const uint64_t nheaps = layout.heaps_per_block(min_block_bytes);
  data_config.bufsz = nheaps * layout.data_heap_bytes();
  weights_config.bufsz = nheaps * layout.weights_heap_bytes();
  // the header block must hold HDR_SIZE bytes
  const auto hdr_size = header.has("HDR_SIZE") ? header.get<uint64_t>("HDR_SIZE") : uint64_t{4096}; // NOLINT
  data_config.hdr_bufsz = weights_config.hdr_bufsz = hdr_size;

  std::cerr << "heaps_per_block=" << nheaps << " data_bufsz=" << data_config.bufsz
            << " weights_bufsz=" << weights_config.bufsz << " nbufs=" << base.nbufs << std::endl;

  if (print_only)
  {
    std::cout << "# data header\n" << layout.make_data_header(header).raw()
              << "\n# weights header\n" << layout.make_weights_header(header).raw();
    return EXIT_SUCCESS;
  }

  // Block the termination signals before creating anything so that they are
  // only delivered via sigwait below and the destructors always run.
  sigset_t signals;
  sigemptyset(&signals);
  sigaddset(&signals, SIGINT);
  sigaddset(&signals, SIGTERM);
  sigaddset(&signals, SIGHUP);
  pthread_sigmask(SIG_BLOCK, &signals, nullptr);

  RingBuffer data_ring(data_config);
  RingBuffer weights_ring(weights_config);

  // a controlling process waits for this line before starting the writer
  std::cout << "READY" << std::endl;

  int received = 0;
  sigwait(&signals, &received);
  std::cerr << "signal " << received << " received, destroying ring buffers" << std::endl;
  return EXIT_SUCCESS;
}
catch (const std::exception& exc)
{
  std::cerr << "ska_pst_bench_smrb: " << exc.what() << std::endl;
  return EXIT_FAILURE;
}
