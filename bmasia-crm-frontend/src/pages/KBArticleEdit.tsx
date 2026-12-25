import React from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import KBArticleForm from '../components/KBArticleForm';

const KBArticleEdit: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const back = () => navigate(`/knowledge-base/${id}`, { replace: true });
  return <KBArticleForm key={id} articleId={id} onSave={back} onCancel={back} />;
};

export default KBArticleEdit;
