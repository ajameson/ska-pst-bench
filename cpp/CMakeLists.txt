cmake_minimum_required(VERSION 3.16)

project(ska_pst_bench VERSION 2.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

# PSRDADA: found via pkg-config. Point PKG_CONFIG_PATH (or -DPSRDADA_ROOT=...)
# at the install, e.g. -DPSRDADA_ROOT=$HOME/opt/psrdada
set(PSRDADA_ROOT "" CACHE PATH "PSRDADA install prefix")
if(PSRDADA_ROOT)
  set(ENV{PKG_CONFIG_PATH} "${PSRDADA_ROOT}/lib/pkgconfig:$ENV{PKG_CONFIG_PATH}")
endif()
find_package(PkgConfig REQUIRED)
pkg_check_modules(PSRDADA REQUIRED IMPORTED_TARGET psrdada)
find_package(Threads REQUIRED)

add_library(ska_pst_bench STATIC
  src/AsciiHeader.cpp
  src/SkaLayout.cpp
  src/RingBuffer.cpp
  src/StreamWriter.cpp
)
target_include_directories(ska_pst_bench PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_link_libraries(ska_pst_bench PUBLIC PkgConfig::PSRDADA Threads::Threads)
target_compile_options(ska_pst_bench PRIVATE -Wall -Wextra)

foreach(app ska_pst_bench_smrb ska_pst_bench_writer)
  add_executable(${app} apps/${app}.cpp)
  target_link_libraries(${app} PRIVATE ska_pst_bench)
  target_compile_options(${app} PRIVATE -Wall -Wextra)
  # find libpsrdada at run time without LD_LIBRARY_PATH
  set_target_properties(${app} PROPERTIES INSTALL_RPATH "${PSRDADA_LIBRARY_DIRS}" BUILD_RPATH "${PSRDADA_LIBRARY_DIRS}")
endforeach()

install(TARGETS ska_pst_bench_smrb ska_pst_bench_writer RUNTIME DESTINATION bin)

option(BUILD_TESTING "Build the unit tests (needs GoogleTest)" ON)
if(BUILD_TESTING)
  find_package(GTest)
  if(GTest_FOUND)
    enable_testing()
    add_executable(ska_pst_bench_tests
      tests/AsciiHeaderTest.cpp
      tests/SkaLayoutTest.cpp
      tests/RingBufferIntegrationTest.cpp
    )
    target_link_libraries(ska_pst_bench_tests PRIVATE ska_pst_bench GTest::gtest_main)
    set_target_properties(ska_pst_bench_tests PROPERTIES BUILD_RPATH "${PSRDADA_LIBRARY_DIRS}")
    include(GoogleTest)
    gtest_discover_tests(ska_pst_bench_tests)
  else()
    message(STATUS "GoogleTest not found: tests disabled (set GTest_DIR or CMAKE_PREFIX_PATH)")
  endif()
endif()
