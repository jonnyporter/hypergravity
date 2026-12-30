#pragma once

#include "lexical.hpp"
#include <memory>

namespace perigee {

// The CPU model and the transformer head can learn the same labels in
// different orders. Keep scores in the transformer's order throughout.
struct Cascade {
    std::shared_ptr<lexical::Model> text;
    std::vector<int> order;
    double fraction=.2;
    float weight=.25f;

    void open(const std::string& filename,const std::vector<std::string>& labels,double f,double w) {
        if(!(f>0 && f<=1 && w>=0 && w<=16))
            throw std::invalid_argument("Invalid cascade settings");
        auto path=std::filesystem::path(std::u8string(filename.begin(),filename.end()));
        auto data=std::make_shared<lexical::Model>(lexical::Model::load(path));
        std::vector<int> indices;
        for(const auto& s:labels) {
            auto it=std::find(data->labels.begin(),data->labels.end(),s);
            if(it==data->labels.end() || data->labels.size()!=labels.size())
                throw std::invalid_argument("CPU and GPU label sets must match");
            indices.push_back(int(it-data->labels.begin()));
        }
        text=std::move(data);
        order=std::move(indices);
        fraction=f;
        weight=float(w);
    }
};

struct Route {
    std::vector<std::vector<float>> scores;
    std::vector<float> margins;
    std::vector<size_t> selected;
    std::vector<uint8_t> review;

    Route(const Cascade& model,const std::vector<std::string>& texts) {
        const size_t n=texts.size();
        if(!model.text || !n || n>lexical::max_rows)
            throw std::invalid_argument("Invalid classifier batch");
        scores.resize(n);
        margins.resize(n);
        review.resize(n,0);
        selected.resize(n);
        std::iota(selected.begin(),selected.end(),0);
        lexical::parallel(int(n),6,16,[&](int i) {
            float tmp[lexical::max_classes];
            margins[i]=model.text->predict(texts[i],tmp).margin;
            auto& row=scores[i];
            row.reserve(model.order.size());
            for(int j:model.order) row.push_back(tmp[j]);
        });
        const size_t count=std::min(n,size_t(std::ceil(n*model.fraction)));
        // Break ties by request order. Preserve input order for GPU batching.
        if(count<n) {
            std::nth_element(selected.begin(),selected.begin()+count,selected.end(),
                [&](size_t a,size_t b) {
                    if(margins[a]!=margins[b]) return margins[a]<margins[b];
                    return a<b;
                });
            selected.resize(count);
            std::sort(selected.begin(),selected.end());
        }
        for(size_t i:selected) review[i]=1;
    }
};
} // namespace perigee
