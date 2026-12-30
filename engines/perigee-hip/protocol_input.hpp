#pragma once

#include <iostream>
#include <cstring>
#ifdef _WIN32
#include <windows.h>
#endif
#include <limits>
#include <string>
#include <memory>
#include <stdexcept>

namespace perigee {

// Match Hypergravity's 8 MiB limit, including the newline. Discard oversized
// orders through the next newline so a subsequent stop or quit still works.
class ProtocolInput {
    // getline writes the bytes we inspect. Avoid clearing up to 32 MiB
    // at worker launch when the first order may be a few characters.
    size_t capacity;
    std::unique_ptr<char[]> buf;
#ifdef _WIN32
    size_t at=0,available=0;
#endif
public:
    explicit ProtocolInput(size_t max_bytes = 8u << 20) : capacity(max_bytes+1) {
        if(!capacity || capacity>size_t(std::numeric_limits<std::streamsize>::max()))
            throw std::invalid_argument("Invalid protocol input size");
        buf.reset(new char[capacity]);
    }
    enum Result { Line, TooLong, End };

#ifdef _WIN32
    // Read available bytes, even when the writer is waiting for a
    // response. Keep subsequent orders in the same bounded input buffer.
    Result next_pipe(HANDLE pipe,std::string& line) {
        line.clear();
        bool overflow=false;
        for (;;) {
            if (at==available) {
                DWORD count=0;
                DWORD bytes=capacity>65536 ? 65536 : DWORD(capacity);
                const bool ok=ReadFile(pipe,buf.get(),bytes,&count,nullptr)!=0;
                const auto error=ok ? ERROR_SUCCESS : GetLastError();
                if (!ok && error!=ERROR_BROKEN_PIPE && error!=ERROR_MORE_DATA) return End;
                if (!count) return overflow ? TooLong : line.empty() ? End : Line;
                at=0;
                available=count;
            }
            const auto* p=buf.get()+at;
            const auto* e=static_cast<const char*>(std::memchr(p,'\n',available-at));
            const size_t n=e ? size_t(e-p) : available-at;
            at+=n+(e!=nullptr);
            overflow=overflow || n>=capacity-line.size();
            if (!overflow) line.append(p,n);
            if (!e) continue;
            // Match Windows text streams. CRLF counts as one byte.
            if (!line.empty() && line.back()=='\r') line.pop_back();
            return overflow || line.size()+1>=capacity ? TooLong : Line;
        }
    }
#endif

    Result next(std::istream& input, std::string& line) {

#ifdef _WIN32
        if (&input==&std::cin) {
            HANDLE pipe=GetStdHandle(STD_INPUT_HANDLE);
            if (GetFileType(pipe)==FILE_TYPE_PIPE) return next_pipe(pipe,line);
        }
#endif
        line.clear();
        input.getline(buf.get(), (std::streamsize)capacity);
        auto count = input.gcount();
        if (input.bad() || (input.eof() && !count)) return End;
        if (input.fail()) {
            input.clear();
            input.ignore(std::numeric_limits<std::streamsize>::max(), '\n');
            return TooLong;
        }
        if ((size_t)count >= capacity) return TooLong;
        // gcount() includes the delimiter when present, but the buffer does
        // not. Preserve any embedded NUL so that the JSON parser rejects it.
        line.assign(buf.get(), (size_t)count - !input.eof());
        return Line;
    }
};

} // namespace perigee
