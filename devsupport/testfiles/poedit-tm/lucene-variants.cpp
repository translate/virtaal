// Lucene++ indexes holding Poedit's fields (as transmem.cpp writes them)
// in layouts and documents the samples written by Poedit don't show.
#include <lucene++/LuceneHeaders.h>
#include <lucene++/DateField.h>
#include <lucene++/FSDirectory.h>
#include <lucene++/SerialMergeScheduler.h>

using namespace Lucene;

static void add(const IndexWriterPtr& w, const String& id, const String& srclang, const String& lang,
                const String& source, const String& trans, bool withVersion = true)
{
    auto doc = newLucene<Document>();
    doc->add(newLucene<Field>(L"uuid", id, Field::STORE_YES, Field::INDEX_NOT_ANALYZED));
    if (withVersion)
        doc->add(newLucene<Field>(L"v", L"1", Field::STORE_YES, Field::INDEX_NO));
    doc->add(newLucene<Field>(L"created", DateField::timeToString(1700000000), Field::STORE_YES, Field::INDEX_NO));
    doc->add(newLucene<Field>(L"srclang", srclang, Field::STORE_YES, Field::INDEX_NOT_ANALYZED));
    doc->add(newLucene<Field>(L"lang", lang, Field::STORE_YES, Field::INDEX_NOT_ANALYZED));
    doc->add(newLucene<Field>(L"source", source, Field::STORE_YES, Field::INDEX_ANALYZED));
    doc->add(newLucene<Field>(L"trans", trans, Field::STORE_YES, Field::INDEX_NOT_ANALYZED));
    w->updateDocument(newLucene<Term>(L"uuid", id), doc);
}

static IndexWriterPtr open(const std::string& path)
{
    auto dir = FSDirectory::open(StringUtils::toUnicode(path));
    auto w = newLucene<IndexWriter>(dir, newLucene<StandardAnalyzer>(LuceneVersion::LUCENE_CURRENT),
                                    true, IndexWriter::MaxFieldLengthLIMITED);
    w->setMergeScheduler(newLucene<SerialMergeScheduler>());
    return w;
}

static String n(int i) { return StringUtils::toString(i); }

int main(int argc, char** argv)
{
    std::string out = argv[1];

    // Separate files per segment, and a deletion.
    auto w = open(out + "/noncompound");
    w->setUseCompoundFile(false);
    add(w, L"id-1", L"en", L"af", L"Open the file", L"Maak die lêer oop");
    add(w, L"id-2", L"en", L"af", L"Close the file", L"Sluit die lêer");
    add(w, L"id-3", L"en", L"de", L"Smiling \U0001F642", L"Lächelnd \U0001F642");
    w->commit();
    w->deleteDocuments(newLucene<Term>(L"uuid", L"id-2"));
    add(w, L"id-4", L"en", L"af", L"Save the file", L"Stoor die lêer");
    w->close();

    // Segments flushed every two documents share one doc store until the
    // commit, in a .cfx (compound) or as plain .fdx/.fdt files.
    for (int compound = 0; compound < 2; compound++)
    {
        w = open(out + (compound ? "/shared-docstore" : "/shared-docstore-noncompound"));
        w->setUseCompoundFile(compound);
        w->setMaxBufferedDocs(2);
        for (int i = 1; i <= 5; i++)
            add(w, L"id-" + n(i), L"en", L"af", L"Message " + n(i), L"Boodskap " + n(i));
        w->deleteDocuments(newLucene<Term>(L"uuid", L"id-3"));
        w->close();
    }

    // Few deletions in a big segment: a sparse (d-gaps) .del file.
    w = open(out + "/sparse-deletions");
    for (int i = 0; i < 400; i++)
        add(w, L"id-" + n(i), L"en", L"af", L"Message " + n(i), L"Boodskap " + n(i));
    w->commit();
    w->deleteDocuments(newLucene<Term>(L"uuid", L"id-7"));
    w->deleteDocuments(newLucene<Term>(L"uuid", L"id-250"));
    w->close();

    // Poedit before 1.8: no "v" field, C-escaped text; id-3, from 1.8 on,
    // keeps its backslash.
    w = open(out + "/escaped");
    add(w, L"id-1", L"en", L"af", L"First line\\nSecond line", L"Eerste reël\\nTweede reël", false);
    add(w, L"id-2", L"en", L"af", L"Say \\\"hi\\\"\\tand \\\\ go\\q", L"Sê \\\"hallo\\\"\\ten \\\\ gaan\\q", false);
    add(w, L"id-3", L"en", L"af", L"Ends with \\", L"Eindig met \\");
    w->close();
    return 0;
}
