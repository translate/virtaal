// Prints the stored fields of every live document of a Lucene++ index as
// JSON, the way Poedit's ExportData() walks it: [srclang, lang, source,
// trans, uuid] per document. The text is as stored (still C-escaped for a
// document without "v").
#include <lucene++/LuceneHeaders.h>
#include <lucene++/FSDirectory.h>
#include <cstdio>
#include <iostream>

using namespace Lucene;

static std::string json(const String& s)
{
    std::string out = "\"";
    for (unsigned char c : StringUtils::toUTF8(s))
    {
        if (c == '"' || c == '\\')
        {
            out += '\\';
            out += c;
        }
        else if (c < 0x20)
        {
            char escaped[8];
            snprintf(escaped, sizeof escaped, "\\u%04x", c);
            out += escaped;
        }
        else
            out += c;
    }
    return out + "\"";
}

int main(int argc, char** argv)
{
    auto reader = IndexReader::open(FSDirectory::open(StringUtils::toUnicode(argv[1])), true);
    const char* separator = "\n";
    std::cout << "[";
    for (int32_t i = 0; i < reader->maxDoc(); i++)
    {
        if (reader->isDeleted(i))
            continue;
        auto doc = reader->document(i);
        std::cout << separator << "  [";
        const wchar_t* fields[] = {L"srclang", L"lang", L"source", L"trans", L"uuid"};
        for (int f = 0; f < 5; f++)
            std::cout << (f ? ", " : "") << json(doc->get(fields[f]));
        std::cout << "]";
        separator = ",\n";
    }
    std::cout << "\n]\n";
    reader->close();
    return 0;
}
