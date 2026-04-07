cmake_minimum_required(VERSION 3.16)
project(Understand VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_executable(understand src/main.cpp)

if(MSVC)
  target_compile_options(understand PRIVATE /W4 /permissive-)
else()
  target_compile_options(understand PRIVATE -Wall -Wextra -Wpedantic)
endif()
