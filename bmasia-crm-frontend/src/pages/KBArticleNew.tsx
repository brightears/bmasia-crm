import React from 'react';
import { useNavigate } from 'react-router-dom';
import KBArticleForm from '../components/KBArticleForm';

const KBArticleNew: React.FC = () => {
  const navigate = useNavigate();
  return <KBArticleForm onSave={(article) => navigate(`/knowledge-base/${article.id}`, { replace: true })} onCancel={() => navigate('/knowledge-base')} />;
};

export default KBArticleNew;
