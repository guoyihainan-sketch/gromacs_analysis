# -*- coding: utf-8 -*-
import os
from pathlib import Path
from langchain_community.document_loaders import TextLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_community.vectorstores import Chroma

# 从环境变量读取，或者提供默认值
LOCAL_MODEL_PATH = os.environ.get("LOCAL_MODEL_PATH", "./bge-small-zh-v1.5")


def create_vector_store(persist_directory="chroma_db", doc_dir="rag/knowledge_base"):
    print("[RAG] 开始构建向量库...")
    docs = []
    if not os.path.exists(doc_dir):
        print("错误：知识库目录不存在 {}".format(doc_dir))
        return None
    for file in os.listdir(doc_dir):
        if file.endswith(".txt"):
            path = os.path.join(doc_dir, file)
            try:
                loader = TextLoader(path, encoding='utf-8')
                docs.extend(loader.load())
                print("加载本地文档: {}".format(file))
            except Exception as e:
                print("读取文档 {} 失败: {}".format(file, e))
                
    if not docs:
        print("警告：未找到任何文本知识档")
        return None
        
    splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50)
    chunks = splitter.split_documents(docs)
    print("文本分割完成，共 {} 个分块".format(len(chunks)))
    
    embeddings = HuggingFaceEmbeddings(
        model_name=LOCAL_MODEL_PATH,
        model_kwargs={'device': 'cpu'},
        encode_kwargs={'normalize_embeddings': False}
    )
    
    vectordb = Chroma.from_documents(chunks, embeddings, persist_directory=persist_directory)
    vectordb.persist()
    print("向量库构建完成！保存在 {}".format(persist_directory))
    return vectordb


def get_vector_store(persist_directory="chroma_db", knowledge_base_path="rag/knowledge_base"):
    if os.path.exists(persist_directory):
        print("从 {} 加载向量库成功".format(persist_directory))
        embeddings = HuggingFaceEmbeddings(
            model_name=LOCAL_MODEL_PATH,
            model_kwargs={'device': 'cpu'},
            encode_kwargs={'normalize_embeddings': False}
        )
        vectordb = Chroma(persist_directory=persist_directory, embedding_function=embeddings)
        return vectordb
    else:
        print("未找到已有向量库，开始构建...")
        return create_vector_store(persist_directory, knowledge_base_path)
